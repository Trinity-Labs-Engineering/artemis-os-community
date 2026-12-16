from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest import mock


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from triggers import Trigger  # noqa: E402


class ArtemisTriggerTests(unittest.TestCase):
    def test_slots_use_direct_program_changes_one_through_five(self) -> None:
        programs: list[int] = []

        class TestTrigger(Trigger):
            def send_program(self, program: int) -> None:
                programs.append(program)

        trigger = TestTrigger()
        for slot in range(1, 6):
            self.assertEqual(1.25, trigger.activate(slot, lambda: 1.25, tap_ms=20))

        self.assertEqual([1, 2, 3, 4, 5], programs)

    def test_setlist_load_uses_its_mapped_control_change(self) -> None:
        controls: list[tuple[int, int]] = []

        class TestTrigger(Trigger):
            def send_program(self, program: int) -> None:
                pass

            def send_control(self, control: int, value: int) -> None:
                controls.append((control, value))

        TestTrigger().load_setlist(122, 17)

        self.assertEqual([(122, 17)], controls)

    def test_menu_navigation_preserves_source_and_marks_actual_next_song_press(self) -> None:
        programs: list[int] = []

        class TestTrigger(Trigger):
            def send_program(self, program: int) -> None:
                programs.append(program)

        trigger = TestTrigger()
        with mock.patch("triggers.time.sleep"):
            trigger.open_song_menu(4, lambda: 10.0, 20.0)
            marker = trigger.next_song_from_menu(lambda: 11.0, 20.0)
            trigger.exit_song_menu(lambda: 12.0, 20.0)

        self.assertEqual([9, 14, 7, 12, 10, 15], programs)
        self.assertEqual(11.0, marker)

    def test_interrupted_tap_still_releases_footswitch(self) -> None:
        programs: list[int] = []

        class TestTrigger(Trigger):
            def send_program(self, program: int) -> None:
                programs.append(program)

        with mock.patch("triggers.time.sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                TestTrigger().next_song_from_menu(lambda: 0.0, 20.0)

        self.assertEqual([7, 12], programs)
