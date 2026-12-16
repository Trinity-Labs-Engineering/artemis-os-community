#!/usr/bin/env python3
"""Exercise boot acceptance, stale readiness rejection, and rollback safety."""

import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
from contextlib import redirect_stdout
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "build/rootfs/usr/local/sbin/artemis_rauc_boot_health"
LOADER = importlib.machinery.SourceFileLoader("boot_health", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
health = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(health)


class Clock:
    now = 0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeSystem:
    def __init__(self, samples, *, primary="rootfs.0", primary_state="good"):
        self.samples = iter(samples)
        self.last = RuntimeError("No UI ready")
        self.primary_slot = primary
        self.primary_state = primary_state
        self.actions = []

    def readiness(self):
        self.last = next(self.samples, self.last)
        if isinstance(self.last, Exception):
            raise self.last
        return self.last

    def primary(self):
        if isinstance(self.primary_slot, Exception):
            raise self.primary_slot
        return self.primary_slot

    def state(self, slot):
        return self.primary_state

    def mark_good(self):
        self.actions.append("good")

    def mark_bad(self):
        self.actions.append("bad")

    def reboot(self):
        self.actions.append("reboot")

    def record_failure(self, slot, reason):
        self.actions.append("diagnostics")


class BootGateTests(unittest.TestCase):
    def run_gate(self, system, *, timeout=6, stable=2, check_only=False):
        clock = Clock()
        with redirect_stdout(io.StringIO()):
            result = health.gate(system, "rootfs.1", timeout=timeout, stable=stable,
                                 clock=clock.time, sleep=clock.sleep, check_only=check_only)
        return result, clock.now

    def test_healthy_ui_waits_then_commits(self):
        system = FakeSystem([RuntimeError("starting"), ("instance", 10, "100", "invocation")])
        self.assertEqual(self.run_gate(system), (0, 3))
        self.assertEqual(system.actions, ["good"])

    def test_never_ready_diagnoses_marks_bad_and_reboots_trial(self):
        system = FakeSystem([])
        self.assertEqual(self.run_gate(system), (1, 6))
        self.assertEqual(system.actions, ["diagnostics", "bad", "reboot"])

    def test_process_restart_resets_stability_window(self):
        system = FakeSystem([("first",), ("first",), ("second",)])
        self.assertEqual(self.run_gate(system), (0, 4))
        self.assertEqual(system.actions, ["good"])

    def test_readiness_loss_resets_stability_window(self):
        system = FakeSystem([("same",), RuntimeError("browser stopped"), ("same",)])
        self.assertEqual(self.run_gate(system), (0, 4))

    def test_ui_only_ready_at_deadline_is_not_accepted(self):
        system = FakeSystem([RuntimeError("wait")] * 4 + [("ready",)])
        self.assertEqual(self.run_gate(system)[0], 1)
        self.assertNotIn("good", system.actions)

    def test_primary_failure_does_not_invalidate_or_reboot_only_good_slot(self):
        system = FakeSystem([], primary="rootfs.1")
        self.assertEqual(self.run_gate(system)[0], 1)
        self.assertEqual(system.actions, ["diagnostics"])

    def test_unhealthy_fallback_does_not_reboot(self):
        system = FakeSystem([], primary_state="bad")
        self.assertEqual(self.run_gate(system)[0], 1)
        self.assertEqual(system.actions, ["diagnostics"])

    def test_unreadable_selector_does_not_reboot(self):
        system = FakeSystem([], primary=RuntimeError("selector mount failed"))
        self.assertEqual(self.run_gate(system)[0], 1)
        self.assertEqual(system.actions, ["diagnostics"])

    def test_check_only_success_has_no_side_effects(self):
        system = FakeSystem([("ready",)])
        self.assertEqual(self.run_gate(system, check_only=True)[0], 0)
        self.assertEqual(system.actions, [])

    def test_check_only_failure_has_no_side_effects(self):
        system = FakeSystem([])
        self.assertEqual(self.run_gate(system, check_only=True)[0], 1)
        self.assertEqual(system.actions, [])

    def test_mark_good_failure_never_reports_success(self):
        system = FakeSystem([("ready",)])
        with patch.object(system, "mark_good", side_effect=RuntimeError("write failed")):
            self.assertEqual(self.run_gate(system)[0], 1)
        self.assertEqual(system.actions, ["diagnostics", "bad", "reboot"])

    def test_mark_bad_failure_does_not_reboot(self):
        system = FakeSystem([])
        with patch.object(system, "mark_bad", side_effect=RuntimeError("write failed")):
            self.assertEqual(self.run_gate(system)[0], 1)
        self.assertEqual(system.actions, ["diagnostics"])


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.system = health.System()
        self.payload = {"ok": True, "ready": True, "bootId": self.system.boot_id,
                        "instanceId": "current-instance", "pid": 100}
        self.status = "ActiveState=active\nMainPID=90\nInvocationID=current"

    def test_only_successful_promotion_marks_this_boot_for_release_notes(self):
        for primary, expected in (("rootfs.0", "rootfs.1"), ("rootfs.1", "ordinary")):
            with self.subTest(primary=primary), TemporaryDirectory() as temp:
                marker = Path(temp) / "accepted-update"
                with (patch.object(health, "booted_slot", return_value="rootfs.1"),
                      patch.object(self.system, "check_storage"),
                      patch.object(self.system, "primary", return_value=primary),
                      patch.object(health, "Path", return_value=marker),
                      patch.object(health, "command") as command):
                    command.side_effect = RuntimeError("mark-good failed")
                    with self.assertRaises(RuntimeError):
                        self.system.mark_good()
                    self.assertFalse(marker.exists())
                    command.side_effect = None
                    self.system.mark_good()
                    self.assertEqual(marker.read_text(), expected)
                    with patch.object(self.system, "primary", return_value="rootfs.1"):
                        self.system.mark_good()
                    self.assertEqual(marker.read_text(), expected)

    def test_rollback_reboot_uses_pid1_without_logind_or_force(self):
        with patch.object(health, 'command') as command:
            self.system.reboot()
        command.assert_called_once_with(
            '/usr/bin/systemctl', '--no-block', '--job-mode=replace-irreversibly',
            'start', 'reboot.target', timeout=10)

    def readiness(self):
        response = io.BytesIO(json.dumps(self.payload).encode())
        response.geturl = lambda: self.system.url
        with patch.object(self.system.http, "open", return_value=response), \
                patch.object(health, "command", return_value=self.status), \
                patch.object(health, "process_group", return_value="/system.slice/artemis-kiosk.service"), \
                patch.object(health, "process_identity", return_value="start"):
            return self.system.readiness()

    def test_current_ready_endpoint_is_accepted(self):
        self.assertEqual(self.readiness(), ("current-instance", 100, "start", "current", 90,
                                           "start", "/system.slice/artemis-kiosk.service"))

    def test_pam_session_cgroup_is_accepted_for_current_main_pid(self):
        response = io.BytesIO(json.dumps(self.payload).encode())
        response.geturl = lambda: self.system.url
        stat = "100 (python) S " + " ".join(str(i) for i in range(4, 53))
        group = "/user.slice/user-1001.slice/session-3.scope"
        with patch.object(self.system.http, "open", return_value=response), \
                patch.object(health, "command", return_value=self.status), \
                patch.object(Path, "read_text", side_effect=[
                    f"0::{group}\n", f"0::{group}\n", stat, f"0::{group}\n", stat]):
            self.assertEqual(self.system.readiness(), (
                "current-instance", 100, "22", "current", 90, "22", group))

    def test_main_pid_restart_resets_observed_identity(self):
        before = self.readiness()
        self.status = self.status.replace("MainPID=90", "MainPID=91")
        self.assertNotEqual(before, self.readiness())

    def test_legacy_ready_flag_alone_is_rejected(self):
        self.payload = {"ok": True, "ready": True}
        with self.assertRaisesRegex(RuntimeError, "this boot"):
            self.readiness()

    def test_previous_boot_payload_is_rejected(self):
        self.payload["bootId"] = "old-boot"
        with self.assertRaisesRegex(RuntimeError, "this boot"):
            self.readiness()

    def test_not_rendered_is_rejected(self):
        self.payload["ready"] = False
        with self.assertRaisesRegex(RuntimeError, "rendered"):
            self.readiness()

    def test_inactive_kiosk_is_rejected(self):
        self.status = self.status.replace("ActiveState=active", "ActiveState=failed")
        with self.assertRaisesRegex(RuntimeError, "not active"):
            self.readiness()

    def test_invalid_process_identity_is_rejected(self):
        for field, value in [("pid", True), ("pid", 0), ("instanceId", "")]:
            with self.subTest(field=field, value=value):
                original = self.payload[field]
                self.payload[field] = value
                with self.assertRaisesRegex(RuntimeError, "process identity"):
                    self.readiness()
                self.payload[field] = original

    def test_unrelated_process_group_is_rejected(self):
        with patch.object(Path, "read_text", return_value="0::/system.slice/unrelated.service\n"):
            with self.assertRaisesRegex(RuntimeError, "outside"):
                health.process_identity(100, "/system.slice/artemis-kiosk.service")

    def test_similarly_named_process_group_is_rejected(self):
        with patch.object(Path, "read_text", return_value="0::/system.slice/artemis-kiosk.service-other\n"):
            with self.assertRaisesRegex(RuntimeError, "outside"):
                health.process_identity(100, "/system.slice/artemis-kiosk.service")

    def test_process_group_child_and_start_time(self):
        stat = "100 (python with (spaces)) S " + " ".join(str(i) for i in range(4, 53))
        with patch.object(Path, "read_text", side_effect=[
                "0::/system.slice/artemis-kiosk.service/child\n", stat]):
            self.assertEqual(health.process_identity(100, "/system.slice/artemis-kiosk.service"), "22")


if __name__ == "__main__":
    unittest.main()
