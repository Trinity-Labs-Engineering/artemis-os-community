from __future__ import annotations

from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from triggers import HelixLtMidoTrigger  # noqa: E402


class HelixLtTriggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.messages = []

        class Mido:
            @staticmethod
            def Message(message_type: str, **kwargs):
                return (message_type, kwargs)

        class Port:
            def send(_, message) -> None:
                self.messages.append(message)

        self.trigger = HelixLtMidoTrigger.__new__(HelixLtMidoTrigger)
        self.trigger._mido = Mido
        self.trigger._port = Port()
        self.trigger._channel = 0

    def test_snapshot_mapping_uses_cc_1_69_values_zero_through_four(self) -> None:
        for slot in range(1, 6):
            self.trigger.activate(slot, lambda: 1.25, tap_ms=20)

        self.assertEqual(
            [("control_change", {"channel": 0, "control": 69, "value": value}) for value in range(5)],
            self.messages,
        )

    def test_initial_state_uses_cc_1_69_value_seven(self) -> None:
        self.trigger.enter_jam()

        self.assertEqual(
            [("control_change", {"channel": 0, "control": 69, "value": 7})], self.messages
        )
