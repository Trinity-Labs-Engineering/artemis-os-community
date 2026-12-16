#!/usr/bin/env python3
"""Interactive diagnostic sender and asynchronous receiver for MIDI ports."""

from __future__ import annotations

import argparse
import math
import shlex
import statistics
import sys
import threading
import time
from typing import Any

try:
    import readline
except ImportError:  # pragma: no cover - readline is platform-dependent.
    readline = None


DEFAULT_PORT_SELECTOR = "X18/XR18"
ROUND_TRIP_MESSAGE = (0, 127, 126)  # MIDI channel 1, controller 127, value 126.
MIDI_CLOCKS_PER_QUARTER_NOTE = 24
MAX_CLOCK_BPM = 1000.0

HELP = """Commands (channels are the human MIDI range 1-16):
  ports                         List Mido input and output ports.
  status                        Show the selected input and output ports.
  pc CHANNEL PROGRAM            Send a Program Change, for example: pc 1 6
  cc CHANNEL CONTROL VALUE      Send a Control Change.
  note CHANNEL NOTE VELOCITY    Send a Note On (velocity 0 is Note Off).
  raw BYTE [BYTE ...]           Send raw decimal or 0x-prefixed MIDI bytes.
  clock start BPM               Start as MIDI clock master at BPM (24 PPQN).
  clock bpm BPM                 Change the running clock rate without stopping.
  clock stop                    Stop the clock master and send MIDI Stop.
  clock status                  Show clock-master state and rate.
  help                          Show this help.
  quit | exit                   Close the port and leave.

Program, control, value, and note must be in the MIDI 0-127 range. Raw bytes
may use the full 0-255 range (for example, `raw 0xC0 6`).
"""


class ReplError(ValueError):
    """A command that can be shown to the user without a traceback."""


def output_ports(mido: Any) -> list[str]:
    return list(mido.get_output_names())


def input_ports(mido: Any) -> list[str]:
    return list(mido.get_input_names())


def resolve_port(mido: Any, selector: str, *, direction: str) -> str:
    ports = output_ports(mido) if direction == "output" else input_ports(mido)
    matches = [name for name in ports if selector.lower() in name.lower()]
    if len(matches) == 1:
        return matches[0]
    available = "\n  ".join(ports) or "(none)"
    raise ReplError(
        f"MIDI {direction} port selector {selector!r} matched {len(matches)} ports.\n"
        f"Available {direction} ports:\n  {available}"
    )


def human_channel(value: str) -> int:
    channel = integer(value, "channel")
    if not 1 <= channel <= 16:
        raise ReplError("channel must be in the human MIDI range 1-16")
    return channel - 1


def integer(value: str, label: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise ReplError(f"{label} must be an integer (decimal or 0x-prefixed hex)") from exc


def midi_data(value: str, label: str) -> int:
    number = integer(value, label)
    if not 0 <= number <= 127:
        raise ReplError(f"{label} must be in the MIDI range 0-127")
    return number


def raw_byte(value: str) -> int:
    number = integer(value, "raw byte")
    if not 0 <= number <= 255:
        raise ReplError("raw byte must be in the byte range 0-255")
    return number


def clock_bpm(value: str | float) -> float:
    try:
        bpm = float(value)
    except (TypeError, ValueError) as exc:
        raise ReplError("clock BPM must be a number") from exc
    if not math.isfinite(bpm) or not 0 < bpm <= MAX_CLOCK_BPM:
        raise ReplError(f"clock BPM must be greater than 0 and no more than {MAX_CLOCK_BPM:g}")
    return bpm


def make_message(mido: Any, words: list[str]) -> Any | None:
    if not words:
        return None
    command = words[0].lower()
    arguments = words[1:]
    if command == "pc":
        if len(arguments) != 2:
            raise ReplError("usage: pc CHANNEL PROGRAM")
        return mido.Message(
            "program_change",
            channel=human_channel(arguments[0]),
            program=midi_data(arguments[1], "program"),
        )
    if command == "cc":
        if len(arguments) != 3:
            raise ReplError("usage: cc CHANNEL CONTROL VALUE")
        return mido.Message(
            "control_change",
            channel=human_channel(arguments[0]),
            control=midi_data(arguments[1], "control"),
            value=midi_data(arguments[2], "value"),
        )
    if command == "note":
        if len(arguments) != 3:
            raise ReplError("usage: note CHANNEL NOTE VELOCITY")
        return mido.Message(
            "note_on",
            channel=human_channel(arguments[0]),
            note=midi_data(arguments[1], "note"),
            velocity=midi_data(arguments[2], "velocity"),
        )
    if command == "raw":
        if not arguments:
            raise ReplError("usage: raw BYTE [BYTE ...]")
        return mido.Message.from_bytes([raw_byte(value) for value in arguments])
    raise ReplError(f"unknown command {command!r}; enter 'help' for commands")


def message_text(action: str, message: Any) -> str:
    channel = getattr(message, "channel", None)
    prefix = f"{time.strftime('%H:%M:%S')} "
    if channel is not None:
        prefix += f"MIDI channel {channel + 1}: "
    return prefix + f"{action} {message}"


def send_message(
    port: Any | None,
    message: Any,
    *,
    dry_run: bool,
    report: Any,
    send_lock: threading.Lock | None = None,
) -> None:
    if dry_run:
        report(message_text("would send", message))
        return
    assert port is not None
    if send_lock is None:
        port.send(message)
    else:
        with send_lock:
            port.send(message)
    report(message_text("sent", message))


class MidiClockMaster:
    """Send MIDI Timing Clock on a background thread without blocking the REPL."""

    def __init__(
        self,
        mido: Any,
        output: Any | None,
        *,
        dry_run: bool,
        report: Any,
        send_lock: threading.Lock,
    ) -> None:
        self._mido = mido
        self._output = output
        self._dry_run = dry_run
        self._report = report
        self._send_lock = send_lock
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._rate_changed = threading.Event()
        self._thread: threading.Thread | None = None
        self._bpm: float | None = None

    @property
    def active(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop_event.is_set()

    @property
    def bpm(self) -> float | None:
        with self._state_lock:
            return self._bpm

    def _send(self, message_type: str) -> None:
        if self._dry_run:
            return
        assert self._output is not None
        with self._send_lock:
            self._output.send(self._mido.Message(message_type))

    def start(self, bpm: float) -> None:
        bpm = clock_bpm(bpm)
        if self.active:
            self.set_bpm(bpm)
            return
        with self._state_lock:
            self._bpm = bpm
        self._stop_event.clear()
        self._rate_changed.clear()
        self._send("start")
        self._thread = threading.Thread(target=self._run, name="midi-clock-master", daemon=True)
        self._thread.start()
        qualifier = "DRY RUN - " if self._dry_run else ""
        self._report(
            f"=== {qualifier}MIDI CLOCK MASTER STARTED: {bpm:g} BPM, "
            f"{MIDI_CLOCKS_PER_QUARTER_NOTE} PPQN ==="
        )

    def set_bpm(self, bpm: float) -> None:
        if not self.active:
            raise ReplError("clock master is stopped; use: clock start BPM")
        bpm = clock_bpm(bpm)
        with self._state_lock:
            self._bpm = bpm
        self._rate_changed.set()
        self._report(f"=== MIDI CLOCK MASTER RATE: {bpm:g} BPM ===")

    def stop(self) -> None:
        if not self.active:
            return
        self._stop_event.set()
        self._rate_changed.set()
        assert self._thread is not None
        self._thread.join()
        self._send("stop")
        self._thread = None
        self._report("=== MIDI CLOCK MASTER STOPPED ===")

    def status(self) -> str:
        if not self.active:
            return "MIDI clock master: STOPPED"
        return f"MIDI clock master: SENDING at {self.bpm:g} BPM ({MIDI_CLOCKS_PER_QUARTER_NOTE} PPQN)"

    def _run(self) -> None:
        deadline = time.perf_counter()
        try:
            while not self._stop_event.is_set():
                self._send("clock")
                bpm = self.bpm
                assert bpm is not None
                interval = 60.0 / (bpm * MIDI_CLOCKS_PER_QUARTER_NOTE)
                deadline += interval
                now = time.perf_counter()
                if deadline <= now:
                    # Do not send a burst of catch-up ticks after the process
                    # was descheduled; evenly spaced current ticks are safer.
                    deadline = now + interval
                timeout = deadline - now
                if self._rate_changed.wait(timeout):
                    self._rate_changed.clear()
                    deadline = time.perf_counter()
        except Exception as exc:  # The REPL must survive a backend error in this thread.
            self._stop_event.set()
            self._report(f"ERROR: MIDI clock master stopped: {exc}")


def print_ports(mido: Any) -> None:
    print("MIDI input ports:")
    for name in input_ports(mido):
        print(f"  {name}")
    print("MIDI output ports:")
    for name in output_ports(mido):
        print(f"  {name}")


def run_repl(
    mido: Any,
    output_name: str,
    input_name: str | None,
    *,
    dry_run: bool,
    initial_clock_bpm: float | None = None,
) -> int:
    print_lock = threading.Lock()
    send_lock = threading.Lock()

    def report(text: str) -> None:
        with print_lock:
            print(text, flush=True)

    output = None
    receiver = None
    clock_master = None
    try:
        if readline is not None:
            # input() uses readline when it is available, which enables the
            # terminal's up/down command history (and normal line editing).
            readline.parse_and_bind("set enable-keypad on")
        if input_name is not None:
            # python-rtmidi calls this callback as MIDI arrives; the REPL's
            # input() loop remains available for outgoing diagnostic messages.
            receiver = mido.open_input(
                input_name,
                callback=lambda message: report(message_text("received", message)),
            )
        if not dry_run:
            output = mido.open_output(output_name)
        clock_master = MidiClockMaster(
            mido,
            output,
            dry_run=dry_run,
            report=report,
            send_lock=send_lock,
        )

        target = f"{output_name!r}" if not dry_run else f"dry run for {output_name!r}"
        print(f"MIDI diagnostic REPL: {target}")
        print(f"Monitoring MIDI IN: {input_name}" if input_name else "MIDI IN monitoring disabled")
        print("Enter 'help' for commands. PC 1 6 sends PC 6 on MIDI channel 1.")
        print("Clock-master example: clock start 120")
        if initial_clock_bpm is not None:
            clock_master.start(initial_clock_bpm)
        while True:
            try:
                if clock_master.active:
                    prompt = f"midi [CLOCK MASTER {clock_master.bpm:g} BPM]> "
                else:
                    prompt = "midi> "
                line = input(prompt)
            except EOFError:
                print()
                break
            try:
                words = shlex.split(line)
                if not words:
                    continue
                command = words[0].lower()
                if command in {"quit", "exit"}:
                    break
                if command == "help":
                    print(HELP, end="")
                    continue
                if command == "ports":
                    print_ports(mido)
                    continue
                if command == "status":
                    print(f"Selected MIDI OUT: {output_name}")
                    print(f"Selected MIDI IN: {input_name or '(disabled)'}")
                    print(clock_master.status())
                    continue
                if command == "clock":
                    arguments = words[1:]
                    if arguments == ["status"]:
                        print(clock_master.status())
                    elif arguments == ["stop"]:
                        if not clock_master.active:
                            raise ReplError("clock master is already stopped")
                        clock_master.stop()
                    elif len(arguments) == 2 and arguments[0] in {"start", "bpm"}:
                        bpm = clock_bpm(arguments[1])
                        if arguments[0] == "start":
                            clock_master.start(bpm)
                        else:
                            clock_master.set_bpm(bpm)
                    else:
                        raise ReplError("usage: clock start BPM | clock bpm BPM | clock stop | clock status")
                    continue
                message = make_message(mido, words)
                if message is not None:
                    send_message(output, message, dry_run=dry_run, report=report, send_lock=send_lock)
            except (ReplError, ValueError) as exc:
                report(f"ERROR: {exc}")
    except KeyboardInterrupt:
        print("\nMIDI REPL interrupted.", file=sys.stderr)
        return 130
    finally:
        if clock_master is not None:
            clock_master.stop()
        if receiver is not None:
            receiver.close()
        if output is not None:
            output.close()
    return 0


def run_round_trip(
    mido: Any,
    output_name: str,
    input_name: str,
    *,
    count: int,
    timeout: float,
    interval: float,
) -> int:
    """Measure a CC 1 127 126 loop through a device configured for MIDI Thru."""
    received: list[tuple[Any, int]] = []
    received_lock = threading.Lock()

    def receive(message: Any) -> None:
        # Timestamp in the RtMidi callback, rather than after a polling delay.
        with received_lock:
            received.append((message, time.perf_counter_ns()))

    message = mido.Message(
        "control_change",
        channel=ROUND_TRIP_MESSAGE[0],
        control=ROUND_TRIP_MESSAGE[1],
        value=ROUND_TRIP_MESSAGE[2],
    )
    latencies_ms: list[float] = []
    receiver = None
    output = None
    try:
        receiver = mido.open_input(input_name, callback=receive)
        output = mido.open_output(output_name)
        print(f"MIDI round-trip latency: {output_name!r} -> device (Thru) -> {input_name!r}")
        print("Sending CC 1 127 126. Press Ctrl-C to stop.")
        for sample in range(1, count + 1):
            # Ignore traffic that arrived before this send. Samples are strictly
            # sequential, so a timeout ends the test instead of risking a late
            # response being attributed to the next send.
            with received_lock:
                received.clear()
            sent_at = time.perf_counter_ns()
            output.send(message)
            deadline = sent_at + int(timeout * 1_000_000_000)
            returned_at: int | None = None
            while time.perf_counter_ns() < deadline:
                with received_lock:
                    for incoming, timestamp in received:
                        if (
                            incoming.type == "control_change"
                            and incoming.channel == ROUND_TRIP_MESSAGE[0]
                            and incoming.control == ROUND_TRIP_MESSAGE[1]
                            and incoming.value == ROUND_TRIP_MESSAGE[2]
                        ):
                            returned_at = timestamp
                            break
                if returned_at is not None:
                    break
                time.sleep(0.0005)
            if returned_at is None:
                print(f"{sample}/{count}: TIMEOUT after {timeout * 1000:.1f} ms", file=sys.stderr)
                return 1
            latency_ms = (returned_at - sent_at) / 1_000_000
            latencies_ms.append(latency_ms)
            print(f"{sample}/{count}: {latency_ms:.3f} ms")
            if sample != count:
                time.sleep(interval)
    except KeyboardInterrupt:
        print("Round-trip test interrupted.", file=sys.stderr)
        return 130
    finally:
        if receiver is not None:
            receiver.close()
        if output is not None:
            output.close()

    print(
        "Round-trip latency (ms): "
        f"min {min(latencies_ms):.3f}, median {statistics.median(latencies_ms):.3f}, "
        f"mean {statistics.mean(latencies_ms):.3f}, max {max(latencies_ms):.3f}"
    )
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument(
        "--port",
        default=DEFAULT_PORT_SELECTOR,
        help="Unique Mido output-port name fragment (default: X18/XR18).",
    )
    result.add_argument(
        "--input-port",
        default=DEFAULT_PORT_SELECTOR,
        help="Unique Mido input-port name fragment to monitor (default: X18/XR18).",
    )
    result.add_argument("--no-input", action="store_true", help="Do not open or monitor a MIDI input port.")
    result.add_argument("--list-ports", action="store_true", help="List MIDI input and output ports, then exit.")
    result.add_argument("--dry-run", action="store_true", help="Parse and print messages without sending them.")
    result.add_argument(
        "--clock-bpm",
        type=clock_bpm,
        metavar="BPM",
        help="Start the REPL as a MIDI clock master at this rate (24 PPQN).",
    )
    result.add_argument(
        "--round-trip",
        action="store_true",
        help="Send CC 1 127 126 and measure its return through a device configured for MIDI Thru.",
    )
    result.add_argument("--round-trip-count", type=int, default=10, help="Round-trip samples to take (default: 10).")
    result.add_argument("--round-trip-timeout", type=float, default=1.0, help="Seconds to wait for each return (default: 1).")
    result.add_argument("--round-trip-interval", type=float, default=0.1, help="Seconds between samples (default: 0.1).")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        import mido
    except ImportError:
        print("ERROR: mido/python-rtmidi are not installed; run: python -m pip install -r requirements.txt", file=sys.stderr)
        return 2
    if args.list_ports:
        print_ports(mido)
        return 0
    if args.round_trip and args.no_input:
        print("ERROR: --round-trip requires a MIDI input port.", file=sys.stderr)
        return 2
    if args.round_trip and args.dry_run:
        print("ERROR: --round-trip cannot be used with --dry-run.", file=sys.stderr)
        return 2
    if args.round_trip and args.clock_bpm is not None:
        print("ERROR: --round-trip cannot be used with --clock-bpm.", file=sys.stderr)
        return 2
    if args.round_trip and (args.round_trip_count <= 0 or args.round_trip_timeout <= 0 or args.round_trip_interval < 0):
        print("ERROR: round-trip count and timeout must be positive; interval cannot be negative.", file=sys.stderr)
        return 2
    try:
        output_name = resolve_port(mido, args.port, direction="output")
        input_name = None if args.no_input else resolve_port(mido, args.input_port, direction="input")
        if args.round_trip:
            assert input_name is not None
            return run_round_trip(
                mido,
                output_name,
                input_name,
                count=args.round_trip_count,
                timeout=args.round_trip_timeout,
                interval=args.round_trip_interval,
            )
        return run_repl(
            mido,
            output_name,
            input_name,
            dry_run=args.dry_run,
            initial_clock_bpm=args.clock_bpm,
        )
    except (OSError, ReplError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
