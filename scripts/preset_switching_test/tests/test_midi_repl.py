from __future__ import annotations

from pathlib import Path
import sys
import threading
import time
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from midi_repl import MidiClockMaster, ReplError, clock_bpm  # noqa: E402


class FakeMessage:
    def __init__(self, message_type: str) -> None:
        self.type = message_type


class FakeMido:
    Message = FakeMessage


class RecordingPort:
    def __init__(self) -> None:
        self.messages: list[tuple[str, float]] = []

    def send(self, message: FakeMessage) -> None:
        self.messages.append((message.type, time.perf_counter()))


class MidiClockMasterTests(unittest.TestCase):
    def test_clock_sends_transport_and_24_ppqn_timing_messages(self) -> None:
        port = RecordingPort()
        reports: list[str] = []
        master = MidiClockMaster(
            FakeMido,
            port,
            dry_run=False,
            report=reports.append,
            send_lock=threading.Lock(),
        )

        master.start(600)
        deadline = time.monotonic() + 1.0
        while sum(message_type == "clock" for message_type, _ in port.messages) < 8:
            if time.monotonic() >= deadline:
                break
            time.sleep(0.005)
        master.stop()

        message_types = [message_type for message_type, _ in port.messages]
        self.assertEqual("start", message_types[0])
        self.assertEqual("stop", message_types[-1])
        self.assertGreaterEqual(message_types.count("clock"), 8)
        self.assertTrue(any("CLOCK MASTER STARTED" in report for report in reports))
        self.assertTrue(any("CLOCK MASTER STOPPED" in report for report in reports))

    def test_rate_can_change_while_clock_is_running(self) -> None:
        master = MidiClockMaster(
            FakeMido,
            RecordingPort(),
            dry_run=True,
            report=lambda _text: None,
            send_lock=threading.Lock(),
        )

        master.start(120)
        master.set_bpm(98.5)
        self.assertTrue(master.active)
        self.assertEqual(98.5, master.bpm)
        self.assertIn("98.5 BPM", master.status())
        master.stop()
        self.assertFalse(master.active)

    def test_bpm_validation_rejects_unsafe_values(self) -> None:
        for value in ("0", "-1", "nan", "inf", "1001", "not-a-number"):
            with self.subTest(value=value), self.assertRaises(ReplError):
                clock_bpm(value)


if __name__ == "__main__":
    unittest.main()
