#!/usr/bin/env python3
"""Unit tests for the Raspberry Pi power-button hold policy."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import socket
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "build/rootfs/usr/local/bin/artemis_power_button"
LOADER = importlib.machinery.SourceFileLoader("artemis_power_button", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
assert SPEC is not None
POWER_BUTTON = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(POWER_BUTTON)


class HoldTrackerTests(unittest.TestCase):
    def test_short_press_does_not_trigger(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)

        self.assertFalse(tracker.update(POWER_BUTTON.KEY_PRESSED, 10.0))
        self.assertFalse(tracker.due(12.999))
        self.assertFalse(tracker.update(POWER_BUTTON.KEY_RELEASED, 12.999))
        self.assertTrue(tracker.short_pressed)
        self.assertFalse(tracker.due(20.0))

    def test_continuous_three_second_hold_triggers_once(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)

        tracker.update(POWER_BUTTON.KEY_PRESSED, 10.0)
        self.assertAlmostEqual(tracker.timeout(10.25), 2.75)
        self.assertTrue(tracker.due(13.0))
        self.assertFalse(tracker.due(14.0))
        self.assertFalse(tracker.update(POWER_BUTTON.KEY_RELEASED, 14.0))
        self.assertFalse(tracker.short_pressed)

    def test_release_at_threshold_is_only_a_shutdown(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)
        tracker.update(POWER_BUTTON.KEY_PRESSED, 10.0)
        self.assertTrue(tracker.update(POWER_BUTTON.KEY_RELEASED, 13.0))
        self.assertFalse(tracker.short_pressed)

    def test_stray_release_and_repeat_cannot_open_home(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)
        for value in (POWER_BUTTON.KEY_RELEASED, POWER_BUTTON.KEY_REPEAT):
            self.assertFalse(tracker.update(value, 10.0))
            self.assertFalse(tracker.short_pressed)

    def test_short_release_is_emitted_once_and_next_hold_still_works(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)
        tracker.update(POWER_BUTTON.KEY_PRESSED, 10.0)
        tracker.update(POWER_BUTTON.KEY_RELEASED, 10.1)
        self.assertTrue(tracker.short_pressed)
        tracker.update(POWER_BUTTON.KEY_RELEASED, 10.2)
        self.assertFalse(tracker.short_pressed)
        tracker.update(POWER_BUTTON.KEY_PRESSED, 11.0)
        self.assertTrue(tracker.due(14.0))

    def test_missing_houston_does_not_interrupt_button_monitor(self) -> None:
        with mock.patch.object(POWER_BUTTON.socket, "socket", side_effect=OSError("not running")):
            POWER_BUTTON.request_home()

    def test_short_press_notification_uses_a_nonblocking_local_datagram(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            address = str(Path(directory) / "home.sock")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as listener:
                listener.bind(address)
                listener.settimeout(1)
                with mock.patch.object(POWER_BUTTON, "HOME_BUTTON_ADDRESS", address):
                    POWER_BUTTON.request_home()
                self.assertEqual(listener.recv(16), b"home")

    def test_repeat_event_does_not_restart_hold_timer(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)

        tracker.update(POWER_BUTTON.KEY_PRESSED, 10.0)
        self.assertFalse(tracker.update(POWER_BUTTON.KEY_REPEAT, 11.0))
        self.assertTrue(tracker.update(POWER_BUTTON.KEY_REPEAT, 13.0))

    def test_release_requires_a_new_full_hold(self) -> None:
        tracker = POWER_BUTTON.HoldTracker(3.0)

        tracker.update(POWER_BUTTON.KEY_PRESSED, 10.0)
        tracker.update(POWER_BUTTON.KEY_RELEASED, 12.5)
        tracker.update(POWER_BUTTON.KEY_PRESSED, 12.75)
        self.assertFalse(tracker.due(15.5))
        self.assertTrue(tracker.due(15.75))


class DeviceDiscoveryTests(unittest.TestCase):
    def test_finds_only_dedicated_pi_power_button(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            sysfs = root / "sys/class/input"
            devices = root / "dev/input"
            (sysfs / "event0/device").mkdir(parents=True)
            (sysfs / "event1/device").mkdir(parents=True)
            devices.mkdir(parents=True)
            (sysfs / "event0/device/name").write_text("USB Keyboard\n", encoding="utf-8")
            (sysfs / "event1/device/name").write_text("pwr_button\n", encoding="utf-8")

            self.assertEqual(
                POWER_BUTTON.find_power_button(sysfs, devices),
                devices / "event1",
            )


if __name__ == "__main__":
    unittest.main()
