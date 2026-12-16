"""MIDI transports and device-specific preset switching messages."""

from __future__ import annotations

import time
from typing import Callable


class TriggerError(RuntimeError):
    pass


class Trigger:
    def send_program(self, program: int) -> None:
        raise NotImplementedError

    def send_control(self, control: int, value: int) -> None:
        raise NotImplementedError

    def activate(self, slot: int, clock: Callable[[], float], tap_ms: float) -> float:
        if not 1 <= slot <= 5:
            raise TriggerError(f"Preset slot out of range: {slot}")
        marker = clock()
        # PC 1..5 directly selects preset slots 1..5.  This matches the
        # direct-preset-load path used for the Helix comparison rather than
        # routing the command through a simulated footswitch press/release.
        self.send_program(slot)
        return marker

    def enter_jam(self) -> None:
        self.send_program(123)

    def load_setlist(self, controller: int, value: int) -> None:
        if not 0 <= controller <= 127 or not 0 <= value <= 127:
            raise TriggerError(f"Setlist MIDI address out of range: {controller},{value}")
        self.send_control(controller, value)

    def tap_footswitch(self, slot: int, clock: Callable[[], float], tap_ms: float) -> float:
        if not 1 <= slot <= 5:
            raise TriggerError(f"Footswitch slot out of range: {slot}")
        marker = clock()
        self.send_program(slot + 5)
        try:
            time.sleep(tap_ms / 1000.0)
        finally:
            self.send_program(slot + 10)
        return marker

    def open_song_menu(self, active_slot: int, clock: Callable[[], float], tap_ms: float) -> None:
        """Tap the active preset to open Houston's normal Jam invert menu.

        This preserves the current audio. A held FS2 would first select S2,
        changing the source of the song transition before its timing marker.
        """
        self.tap_footswitch(active_slot, clock, tap_ms)

    def next_song_from_menu(self, clock: Callable[[], float], tap_ms: float) -> float:
        """Send FS2's Next Song action, timestamped at its actual MIDI press."""
        return self.tap_footswitch(2, clock, tap_ms)

    def exit_song_menu(self, clock: Callable[[], float], tap_ms: float) -> None:
        self.tap_footswitch(5, clock, tap_ms)

    def close(self) -> None:
        pass


class MidoTrigger(Trigger):
    def __init__(self, port_fragment: str, channel: int):
        try:
            import mido
        except ImportError as exc:
            raise TriggerError("mido/python-rtmidi are not installed; install requirements.txt") from exc
        names = list(mido.get_output_names())
        matches = [name for name in names if port_fragment.lower() in name.lower()]
        if len(matches) != 1:
            raise TriggerError(
                f"MIDI port selector {port_fragment!r} matched {len(matches)} ports: {matches or names}"
            )
        self._mido = mido
        self._port = mido.open_output(matches[0])
        self._channel = channel - 1
        self.name = matches[0]

    def send_program(self, program: int) -> None:
        self._port.send(self._mido.Message("program_change", channel=self._channel, program=program))

    def send_control(self, control: int, value: int) -> None:
        self._port.send(
            self._mido.Message(
                "control_change",
                channel=self._channel,
                control=control,
                value=value,
            )
        )

    def close(self) -> None:
        self._port.close()


class HelixLtMidoTrigger(MidoTrigger):
    """Select Helix LT snapshots through its configured CC 1/69 mapping.

    Values 0 through 4 select the five snapshots under test.  Value 7 is the
    test bench's neutral/initial snapshot, replacing Artemis's PC 123 Jam-mode
    command.  Snapshot selection is a single control-change, so it has no
    corresponding release message.
    """

    SNAPSHOT_CONTROL = 69
    SLOT_VALUES = (0, 1, 2, 3, 4)
    INITIAL_VALUE = 7

    def send_control(self, control: int, value: int) -> None:
        self._port.send(
            self._mido.Message("control_change", channel=self._channel, control=control, value=value)
        )

    def activate(self, slot: int, clock: Callable[[], float], tap_ms: float) -> float:
        if not 1 <= slot <= len(self.SLOT_VALUES):
            raise TriggerError(f"Preset slot out of range for Helix LT: {slot}")
        marker = clock()
        self.send_control(self.SNAPSHOT_CONTROL, self.SLOT_VALUES[slot - 1])
        return marker

    def enter_jam(self) -> None:
        self.send_control(self.SNAPSHOT_CONTROL, self.INITIAL_VALUE)
