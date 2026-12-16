"""Isolated checks of the legacy manual-bench transition, with no devices attached."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import legacy_device
import prepare_manual as prep
from rolling import device, manual_fixture, service
from rolling.model import atomic_json


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.batch = self.root / "qc-example"
        self.unit = {"serial": "abcdef1234567890", "id": "U006", "label": "PCB-002",
                     "phase0": "LEGACY", "phase1": "PASS", "phase2": "PASS",
                     "phase4": "PENDING", "status": "MANUAL", "cleanup_ok": True}
        self.store()
        self.boot = dict(slot="rootfs.1", primary="rootfs.1", health="good", version="v", manifest_hash="hash")
        self.bundle = dict(version="v", manifest_hash="hash")

    def store(self):
        atomic_json(self.batch / "batch.json", {"units": [self.unit], "config": {}})

    def test_only_a_single_open_prior_attempt_can_be_prepared(self):
        self.assertEqual(prep.select_batch([self.batch], "2")[1], self.unit)
        with self.assertRaisesRegex(ValueError, "one existing batch"):
            prep.select_batch([self.batch, self.batch], "2")
        for field, value in [("status", "WAIT_RESET"), ("phase0", "PASS"), ("phase2", "FAIL"),
                             ("cleanup_ok", False), ("phase1", "FAIL"), ("phase4", "RUNNING")]:
            with patch.dict(self.unit, {field: value}):
                self.store()
                with self.assertRaises(ValueError):
                    prep.select_batch([self.batch], "2")

    def test_ssh_serial_is_checked_before_deployment(self):
        session = Mock()
        session.run.return_value = "aaaaaaaaaaaaaaaa\x00"
        with self.assertRaisesRegex(ValueError, "Wrong PCB"):
            prep.login(session, self.unit["serial"])
        session.upload.assert_not_called()

    def test_verified_current_image_skips_install_and_keeps_batch_unchanged(self):
        session = Mock(target="dev@192.168.1.136")
        session.run.side_effect = [self.unit["serial"], json.dumps({"boot": self.boot, "resume": False}),
                                   json.dumps({"ready": True, "manual_fixture": manual_fixture.SHA256})]
        before = (self.batch / "batch.json").read_bytes()
        with (patch.object(prep.usb, "bundle_info", return_value=self.bundle),
              patch.object(prep.usb, "BUNDLE", self.batch / "batch.json"),
              patch.object(prep, "deploy"), patch.object(prep, "install") as install):
            prep.prepare(self.batch, self.unit, session, self.root)
            install.assert_not_called()
        self.assertEqual(before, (self.batch / "batch.json").read_bytes())
        receipt = json.loads((self.root / "manual-preparation.json").read_text())
        self.assertFalse(receipt["usb_transfer_tested"])
        self.assertTrue(receipt["manual"]["ready"])

    def test_active_job_is_monitored_without_a_second_transfer_or_install(self):
        session = Mock()
        serial = self.unit["serial"]
        session.action.side_effect = [
            {"serial": serial, "job": "one"},
            {"state": "succeeded", "message": "done", "active": False, "rebootRequired": True}, {}]
        with patch.object(prep, "transfer") as transfer:
            prep.install(session, self.root, serial, self.bundle, True)
            transfer.assert_not_called()
        self.assertEqual([c.args[0] for c in session.action.call_args_list],
                         ["update-resume", "update-status", "update-reboot"])

    def test_new_image_must_be_healthy_primary_and_match_the_manifest(self):
        self.assertTrue(prep.matches(self.boot, self.bundle))
        for field in ("slot", "primary", "health", "version", "manifest_hash"):
            self.assertFalse(prep.matches({**self.boot, field: "other"}, self.bundle))

    def device_setup(self):
        qc = self.root / "qc"
        self.remote = qc / "qc-example-legacy-U006"
        self.previous = qc / "qc-example-U006"
        self.remote.mkdir(parents=True)
        serial = self.unit["serial"]
        atomic_json(self.previous / "state.json", dict(run_id=self.previous.name, serial=serial, restored=True))
        atomic_json(self.previous / "thermal-summary.json", dict(status="PASS", serial=serial, load_verified=True))
        (self.remote / (manual_fixture.NAME + ".part")).write_bytes(manual_fixture.ARCHIVE.read_bytes())
        data = self.root / "houston/data"
        data.mkdir(parents=True)
        api = Mock(side_effect=lambda path, *args: {
            "/api/updates/status": {"update": {}},
            "/api/usb-transfer": {"usb": {"mode": "local", "localMounted": True,
                                          "mountPoint": str(self.root / "user-files")}},
            "/api/storage/archive": {"archive": {"name": "before.zip"}},
            "/api/storage/restore": {"ok": True},
        }[path])
        for obj, name, replacement in [
                (device, "OWNER", qc / "owner.json"), (device, "ROOT", data),
                (device, "serial", Mock(return_value=serial)), (device, "houston_path", Mock(return_value=data.parent)),
                (device, "stop_houston", Mock()), (device, "start_houston", Mock()),
                (device, "healthy", Mock(return_value=False)), (device, "api", api),
                (Path, "is_mount", Mock(return_value=True)), (service, "boot_status", Mock(return_value=self.boot))]:
            self.stack.enter_context(patch.object(obj, name, replacement))
        return serial

    def test_manual_files_and_original_evidence_survive_setup(self):
        serial = self.device_setup()
        before = (self.previous / "state.json").read_bytes()
        ready = legacy_device.run(self.remote, serial, "prepare", "hash")
        self.assertTrue(ready["ready"])
        self.assertEqual(ready["manual_fixture"], manual_fixture.SHA256)
        self.assertEqual(before, (self.previous / "state.json").read_bytes())
        self.assertFalse(device.OWNER.exists())
        self.assertFalse(manual_fixture.plan(self.remote, device.ROOT))
        device.stop_houston.assert_called_once()
        device.start_houston.assert_called_once()

    def test_wrong_manifest_or_missing_soak_refuses_setup(self):
        serial = self.device_setup()
        with self.assertRaisesRegex(RuntimeError, "approved"):
            legacy_device.run(self.remote, serial, "prepare", "wrong")
        atomic_json(self.previous / "thermal-summary.json", {"status": "FAIL"})
        with self.assertRaisesRegex(RuntimeError, "soak"):
            legacy_device.run(self.remote, serial, "prepare", "hash")
        device.stop_houston.assert_not_called()

    def test_busy_rauc_reuses_only_the_matching_ticket_without_querying_slots(self):
        serial = self.device_setup()
        atomic_json(self.remote / "update-job.json", {"job": "expected", "serial": serial,
                                                      "bundle": self.bundle, "before": self.boot})
        with patch.object(device, "api", return_value={"update": {"active": True, "id": "expected"}}):
            info = legacy_device.run(self.remote, serial, "check", "hash")
            self.assertEqual(info, {"boot": self.boot, "resume": True})
        with patch.object(device, "api", return_value={"update": {"active": True, "id": "other"}}):
            with self.assertRaisesRegex(RuntimeError, "different update"):
                legacy_device.run(self.remote, serial, "check", "hash")
        service.boot_status.assert_not_called()

    def test_empty_board_after_welcome_screen_is_allowed_but_midi_content_is_protected(self):
        self.device_setup()
        manual_fixture.stage(self.remote)
        path = device.ROOT / "pedalboards/my-pedalboard-1.json"
        board = {"id": "my-pedalboard-1", "name": "My Pedalboard 1", "color": "#F15025",
                 "state": {"setupComplete": True, "library": [], "slots": [None] * 5,
                           "fixedSlots": [None, None], "midi": {"devices": [], "messages": []}}}
        atomic_json(path, board)
        self.assertIn(path, manual_fixture.plan(self.remote, device.ROOT))
        board["state"]["midi"]["messages"].append({"channel": 1})
        atomic_json(path, board)
        with self.assertRaisesRegex(ValueError, "configured pedalboard"):
            manual_fixture.plan(self.remote, device.ROOT)

    def test_partial_manual_write_recovers_original_archive(self):
        serial = self.device_setup()
        with patch.object(manual_fixture, "apply", side_effect=OSError("write failed")):
            ready = legacy_device.run(self.remote, serial, "prepare", "hash")
        self.assertIn("restored", ready["warning"])
        device.api.assert_any_call("/api/storage/restore", {"archive": "before.zip"})
        self.assertFalse(device.OWNER.exists())
