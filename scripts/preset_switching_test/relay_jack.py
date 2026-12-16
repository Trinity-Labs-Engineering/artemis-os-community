"""Small JACK client used by the exhaustive Artemis relay test.

Physical mode generates the common source, applies one fixed gain to each
loop return, and meters the five sends plus the two Artemis outputs. Reference
mode routes the same source/gains internally according to a state code.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from dataclasses import dataclass
import errno
import math
import threading
from typing import Iterable

import numpy as np

from populate import _decode_state_code
from relay_signatures import SIGNATURE_CHANNELS


JACK_DEFAULT_AUDIO_TYPE = b"32 bit float mono audio"
JACK_PORT_IS_INPUT = 0x1
JACK_PORT_IS_OUTPUT = 0x2
JACK_NULL_OPTION = 0x00
FEED_CHANNELS = ("input_1", "l1_return", "l2_return", "l3_return", "l4_return", "l5_return")


class JackRelayError(RuntimeError):
    pass


@dataclass(frozen=True)
class MeterReading:
    rms: tuple[float, ...]
    peak: tuple[float, ...]
    frames: int


def _load_jack() -> ctypes.CDLL:
    name = ctypes.util.find_library("jack")
    if not name:
        raise JackRelayError("libjack was not found. Install JACK and start a JACK server.")
    library = ctypes.CDLL(name)
    if getattr(library, "_artemis_relay_configured", False):
        return library

    library.jack_client_open.argtypes = [
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.jack_client_open.restype = ctypes.c_void_p
    library.jack_client_close.argtypes = [ctypes.c_void_p]
    library.jack_client_close.restype = ctypes.c_int
    library.jack_activate.argtypes = [ctypes.c_void_p]
    library.jack_activate.restype = ctypes.c_int
    library.jack_deactivate.argtypes = [ctypes.c_void_p]
    library.jack_deactivate.restype = ctypes.c_int
    library.jack_get_sample_rate.argtypes = [ctypes.c_void_p]
    library.jack_get_sample_rate.restype = ctypes.c_uint32
    library.jack_port_register.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    library.jack_port_register.restype = ctypes.c_void_p
    library.jack_port_get_buffer.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    library.jack_port_get_buffer.restype = ctypes.c_void_p
    library.jack_port_name.argtypes = [ctypes.c_void_p]
    library.jack_port_name.restype = ctypes.c_char_p
    library.jack_set_process_callback.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    library.jack_set_process_callback.restype = ctypes.c_int
    library.jack_set_xrun_callback.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    library.jack_set_xrun_callback.restype = ctypes.c_int
    library.jack_on_shutdown.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    library.jack_on_shutdown.restype = None
    library.jack_connect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    library.jack_connect.restype = ctypes.c_int
    library._artemis_relay_configured = True
    return library


class RelayJackClient:
    """One process-callback JACK client for hardware and control capture."""

    def __init__(
        self,
        *,
        client_name: str,
        loop_gains_db: tuple[float, ...],
        source_frequency_hz: float,
        source_amplitude: float,
        reference_mode: bool,
    ) -> None:
        if len(loop_gains_db) != 5:
            raise JackRelayError("Exactly five loop gains are required.")
        if not 0.0 < source_amplitude <= 1.0:
            raise JackRelayError("Source amplitude must be greater than 0 and no more than 1.")
        self.library = _load_jack()
        status = ctypes.c_uint32()
        self.client = self.library.jack_client_open(
            client_name.encode("utf-8"), JACK_NULL_OPTION, ctypes.byref(status)
        )
        if not self.client:
            raise JackRelayError(
                f"Could not open JACK client {client_name!r} (status 0x{status.value:X}). "
                "Ensure the intended JACK server is running on the test computer."
            )
        self.sample_rate = int(self.library.jack_get_sample_rate(self.client))
        if not math.isfinite(source_frequency_hz) or not 0.0 < source_frequency_hz < self.sample_rate / 2:
            self.close()
            raise JackRelayError(
                f"Source frequency must be positive and below Nyquist ({self.sample_rate / 2:g} Hz)."
            )
        self.client_name = client_name
        self.loop_gains_db = tuple(float(value) for value in loop_gains_db)
        self.loop_gains_linear = tuple(10.0 ** (value / 20.0) for value in loop_gains_db)
        self.source_frequency_hz = float(source_frequency_hz)
        self.source_amplitude = float(source_amplitude)
        self.reference_mode = bool(reference_mode)
        self.running = True
        self.callback_error: str | None = None
        self.xrun_count = 0
        self._active = False
        self._phase = 0.0
        self._reference_state = "00000000"
        self._meter_lock = threading.Lock()
        self._meter_sum_squares = np.zeros(len(SIGNATURE_CHANNELS), dtype=np.float64)
        self._meter_peak = np.zeros(len(SIGNATURE_CHANNELS), dtype=np.float64)
        self._meter_frames = 0
        self.capture_ports = tuple(self._register(name, is_input=True) for name in SIGNATURE_CHANNELS)
        self.feed_ports = tuple(self._register(name, is_input=False) for name in FEED_CHANNELS)
        self._process_callback = ctypes.CFUNCTYPE(
            ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p
        )(self._process)
        self._shutdown_callback = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(self._shutdown)
        self._xrun_callback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(self._xrun)
        if self.library.jack_set_process_callback(self.client, self._process_callback, None) != 0:
            self.close()
            raise JackRelayError("Could not install the JACK process callback.")
        if self.library.jack_set_xrun_callback(self.client, self._xrun_callback, None) != 0:
            self.close()
            raise JackRelayError("Could not install the JACK xrun callback.")
        self.library.jack_on_shutdown(self.client, self._shutdown_callback, None)

    def _register(self, name: str, *, is_input: bool) -> ctypes.c_void_p:
        port = self.library.jack_port_register(
            self.client,
            name.encode("utf-8"),
            JACK_DEFAULT_AUDIO_TYPE,
            JACK_PORT_IS_INPUT if is_input else JACK_PORT_IS_OUTPUT,
            0,
        )
        if not port:
            self.close()
            raise JackRelayError(f"Could not register JACK port {name!r}.")
        return port

    def _buffer(self, port: ctypes.c_void_p, frames: int) -> np.ndarray:
        address = self.library.jack_port_get_buffer(port, frames)
        if not address:
            raise JackRelayError("JACK returned a null audio buffer.")
        array = (ctypes.c_float * frames).from_address(address)
        return np.ctypeslib.as_array(array)

    def _source_block(self, frames: int) -> np.ndarray:
        step = (2.0 * math.pi * self.source_frequency_hz) / self.sample_rate
        phases = self._phase + step * np.arange(frames, dtype=np.float64)
        block = self.source_amplitude * np.sin(phases)
        self._phase = float((self._phase + step * frames) % (2.0 * math.pi))
        return block.astype(np.float32)

    def _reference_blocks(self, source: np.ndarray) -> list[np.ndarray]:
        bus_a, bus_b = _decode_state_code(self._reference_state)
        zero = np.zeros_like(source)
        taps = [zero] * 5

        def route(order: list[int]) -> np.ndarray:
            current = source
            for loop_id in order:
                taps[loop_id - 1] = current
                current = current * self.loop_gains_linear[loop_id - 1]
            return current

        output_1 = route(bus_a)
        output_2 = route(bus_b)
        return [*taps, output_1, output_2]

    def _meter(self, blocks: Iterable[np.ndarray]) -> None:
        materialised = tuple(blocks)
        if not materialised:
            return
        sums = np.asarray([float(np.dot(block, block)) for block in materialised], dtype=np.float64)
        peaks = np.asarray(
            [float(np.max(np.abs(block), initial=0.0)) for block in materialised],
            dtype=np.float64,
        )
        with self._meter_lock:
            self._meter_sum_squares += sums
            self._meter_peak = np.maximum(self._meter_peak, peaks)
            self._meter_frames += len(materialised[0])

    def _process(self, frames: int, _argument: ctypes.c_void_p) -> int:
        try:
            captures = [self._buffer(port, frames) for port in self.capture_ports]
            feeds = [self._buffer(port, frames) for port in self.feed_ports]
            source = self._source_block(frames)
            feeds[0][:] = source
            for index in range(5):
                feeds[index + 1][:] = captures[index] * self.loop_gains_linear[index]
            metered = self._reference_blocks(source) if self.reference_mode else captures
            self._meter(metered)
            return 0
        except Exception as exc:  # ctypes callbacks cannot propagate exceptions safely.
            self.callback_error = str(exc)
            self.running = False
            return 1

    def _shutdown(self, _argument: ctypes.c_void_p) -> None:
        self.running = False

    def _xrun(self, _argument: ctypes.c_void_p) -> int:
        self.xrun_count += 1
        return 0

    def port_name(self, port: ctypes.c_void_p) -> str:
        raw = self.library.jack_port_name(port)
        if not raw:
            raise JackRelayError("JACK did not return a registered port name.")
        return raw.decode("utf-8", errors="replace")

    @property
    def capture_port_names(self) -> tuple[str, ...]:
        return tuple(self.port_name(port) for port in self.capture_ports)

    @property
    def feed_port_names(self) -> tuple[str, ...]:
        return tuple(self.port_name(port) for port in self.feed_ports)

    def activate(self) -> None:
        if self.library.jack_activate(self.client) != 0:
            raise JackRelayError("Could not activate the JACK relay-test client.")
        self._active = True

    def connect_physical_ports(
        self, capture_sources: tuple[str, ...], playback_destinations: tuple[str, ...]
    ) -> None:
        if len(capture_sources) != 7 or len(playback_destinations) != 6:
            raise JackRelayError("Physical routing requires seven capture and six playback ports.")
        for external, own in zip(capture_sources, self.capture_port_names, strict=True):
            self._connect(external, own)
        for own, external in zip(self.feed_port_names, playback_destinations, strict=True):
            self._connect(own, external)

    def _connect(self, source: str, destination: str) -> None:
        result = self.library.jack_connect(
            self.client, source.encode("utf-8"), destination.encode("utf-8")
        )
        if result not in (0, errno.EEXIST):
            raise JackRelayError(
                f"Could not connect {source} -> {destination} (JACK error {result}). "
                "Use list-ports and override the port lists if this graph uses other names."
            )

    def set_reference_state(self, state_code: str) -> None:
        if not self.reference_mode:
            raise JackRelayError("Reference state can only be set in reference mode.")
        _decode_state_code(state_code)
        self._reference_state = state_code

    def reset_meter(self) -> None:
        with self._meter_lock:
            self._meter_sum_squares.fill(0.0)
            self._meter_peak.fill(0.0)
            self._meter_frames = 0

    def meter_reading(self) -> MeterReading:
        if self.callback_error:
            raise JackRelayError(f"JACK process callback failed: {self.callback_error}")
        if not self.running:
            raise JackRelayError("The JACK server shut down during measurement.")
        with self._meter_lock:
            sums = self._meter_sum_squares.copy()
            peaks = self._meter_peak.copy()
            frames = self._meter_frames
        if frames <= 0:
            raise JackRelayError("No JACK audio frames were captured in the measurement window.")
        rms = np.sqrt(sums / frames)
        return MeterReading(tuple(float(value) for value in rms), tuple(float(value) for value in peaks), frames)

    def close(self) -> None:
        client = getattr(self, "client", None)
        if not client:
            return
        if getattr(self, "_active", False):
            self.library.jack_deactivate(client)
            self._active = False
        self.library.jack_client_close(client)
        self.client = None

    def __enter__(self) -> "RelayJackClient":
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()
