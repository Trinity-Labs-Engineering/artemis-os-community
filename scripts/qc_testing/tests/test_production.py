"""Factory workflow contracts with isolated files and simulated hardware."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rolling import device, manual_fixture, service, usb
from rolling.hardware import configuration
from rolling.model import Batch, atomic_json, rename_session
from rolling.terminal import display_units, sessions
from rolling_qc import Controller


class ProductionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.batch = Batch(self.root / "qc-test", configuration())
        self.batch.data["control_directory"] = str(self.root / "control")
        self.controller = Controller(self.batch, "Test")

    def test_names_persist_across_retry_resume_and_rename(self):
        unit = self.batch.add("dev@192.168.1.20", "PCB005", "old")
        self.batch.phase1_done(unit["id"], False, 20, "failure", True)
        self.batch.swap(unit["id"])
        latest = self.batch.add(unit["target"], "", "old", retry_of=unit["id"], usb=True)
        self.assertEqual(latest["label"], "PCB-005")
        self.assertEqual(self.batch.next_label(), "PCB-006")
        self.assertEqual(self.batch.unit("005")["id"], "U002")
        self.assertEqual(self.batch.unit("U001")["detail"], "failure")
        rename_session(self.batch.directory, "Morning run")
        self.assertEqual(sessions(self.root)[0][1], "Morning run")
        self.assertEqual(json.loads((self.batch.directory / "batch.json").read_text())["units"][-1]["status"], "USB_COPY")
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit("pcb005")["phase0"], "FAIL")
        self.assertIsNone(loaded.data["rig_unit"])

    def test_legacy_records_keep_evidence_and_do_not_imply_usb_or_reset(self):
        unit = self.batch.add("dev@192.168.1.20", "", "old")
        unit.update(label="PCB005", status="PASS", phase1="PASS", phase2="PASS", phase3="PASS", cleanup_ok=True)
        del unit["phase0"], unit["phase4"]
        atomic_json(self.batch.directory / "batch.json", self.batch.data)
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit("5")["original_label"], "PCB005")
        self.assertEqual(loaded.unit("5")["phase0"], "LEGACY")
        self.assertEqual(loaded.unit("5")["status"], "WAIT_RESET")
        self.assertEqual(loaded.unit("5")["phase3"], "PASS")

    def test_ambiguous_manual_command_does_not_guess(self):
        for number in (1, 2):
            unit = self.batch.add(f"dev@192.168.1.{number}", "", str(number))
            self.batch.phase1_done(unit["id"], True, 3, "", True)
            self.batch.swap(unit["id"])
            self.batch.soak_done(unit["id"], dict(status="PASS", serial=str(number), duration_s=3,
                                                  elapsed_s=3, max_temp_c=50, load_verified=True))
        with self.assertRaisesRegex(ValueError, "PCB-001, PCB-002"):
            self.controller.command("manual", None)
        self.controller.command("manual 2", None)
        self.assertEqual(self.batch.unit("PCB002")["status"], "MANUAL")
        self.assertEqual(self.batch.unit("1")["status"], "WAIT_MANUAL")
        self.controller.command("manual", None)
        self.assertEqual(self.batch.unit("1")["status"], "MANUAL")

    def test_previous_manual_checklist_resumes_after_its_ip_is_reassigned(self):
        old = self.batch.add("dev@192.168.1.20", "", "old")
        self.batch.phase1_done(old["id"], True, 15, "", True)
        self.batch.swap(old["id"])
        self.batch.soak_done(old["id"], dict(status="PASS", serial="old", duration_s=15,
                                            elapsed_s=15, max_temp_c=50, load_verified=True))
        self.controller.command("manual 1", None)
        self.controller.command("mark 1 guitar pass", None)
        loaded = Batch(self.batch.directory, resume=True)
        controller = Controller(loaded, "Next operator")
        loaded.add(old["target"], "", "new", usb=True)
        controller.command("manual 1", None)
        self.assertIn("guitar: PASS", controller.panel)
        self.assertEqual(len(loaded.unit("1")["manual_history"]), 1)
        self.assertEqual(loaded.unit("1")["phase0"], "LEGACY")
        with self.assertRaisesRegex(ValueError, "another active unit"):
            controller.session(loaded.unit("1"), None)
        with patch("rolling_qc.Session") as session:
            session.return_value.run.return_value = "new"
            with self.assertRaisesRegex(ValueError, "serial does not match"):
                controller.session(loaded.unit("1"), None, "21")
        self.assertEqual(loaded.unit("1")["target"], old["target"])

    def test_manual_pass_from_wait_or_open_checklist_is_a_signed_lower_bound(self):
        self.batch.data["config"]["power_off_seconds"] = 35
        for number in (6, 7):
            unit = self.batch.add(f"dev@192.168.1.{number}", str(number), str(number))
            self.batch.phase1_done(unit["id"], True, 3, "", True)
            self.batch.swap(unit["id"])
            self.batch.soak_done(unit["id"], dict(status="PASS", serial=str(number), duration_s=3,
                                                  elapsed_s=3, max_temp_c=50, load_verified=True))
            if number == 6:
                self.controller.command("manual 6", None)
                self.controller.command("mark 6 leds pass checked", None)
            self.controller.command(f"manual {number} pass", None)
            self.assertEqual((unit["status"], unit["phase3"], unit["phase4"]), ("WAIT_RESET", "PASS", "PENDING"))
            self.assertEqual(len(unit["manual_history"]), 4)
            self.assertTrue(all(row["passed"] for row in unit["manual"].values()))
            self.assertEqual(unit["power_cycles"], 0)
            self.assertNotIn("minimum_power_off_seconds", unit)
            self.assertEqual(unit["manual_attestation"]["minimum_off_seconds"], 35)
            self.assertEqual(unit["manual_attestation"]["operator"], "Test")
            self.assertIn("≥10 power cycles", (self.batch.directory / unit["id"] / "QC.txt").read_text())
            self.assertIsNotNone(unit["timeline"][-1]["end"])
            with self.assertRaises(ValueError):
                self.controller.command(f"manual {number} pass", None)
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit("6")["manual"]["leds"]["note"], "checked")
        self.assertEqual(loaded.unit("7")["status"], "WAIT_RESET")

    def test_manual_pass_cannot_bypass_automation_cleanup_or_failed_mark(self):
        unit = self.batch.add("dev@192.168.1.34", "6", "six")
        with self.assertRaises(ValueError):
            self.controller.command("manual 6 pass", None)
        unit.update(status="MANUAL", phase1="PASS", phase2="PASS", cleanup_ok=False)
        with self.assertRaises(ValueError):
            self.controller.command("manual 6 pass", None)
        unit["cleanup_ok"] = True
        self.controller.command("mark 6 switches fail intermittent", None)
        with self.assertRaisesRegex(ValueError, "failed"):
            self.controller.command("manual 6 pass", None)
        self.assertNotIn("manual_attestation", unit)
        self.assertEqual(unit["status"], "MANUAL")

    def test_phase_zero_blocks_relay_until_same_serial_verified(self):
        unit = self.batch.add("", "", "serial", usb=True)
        with self.assertRaises(ValueError):
            self.batch.update_verified("1", {"verified": True, "serial": "serial"})
        unit["status"] = "WAIT_BOOT"
        with self.assertRaises(ValueError):
            self.batch.update_verified("1", {"verified": True, "serial": "wrong"})
        self.batch.update_verified("1", {"verified": True, "serial": "serial"})
        self.assertEqual((unit["phase0"], unit["phase1"], unit["status"]), ("PASS", "PENDING", "WAIT_RIG"))
        self.assertIsNone(self.batch.data["rig_unit"])
        self.assertIsNotNone(unit["timeline"][0]["end"])
        with self.assertRaises(ValueError):
            self.batch.start_relay("1", {"serial": "other"})
        self.batch.start_relay("1", {"serial": "serial"})
        self.assertEqual(self.batch.data["rig_unit"], unit["id"])
        self.assertEqual(unit["timeline"][1]["phase"], 1)

    def test_bad_archive_receipt_keeps_unit_at_verify_without_taking_rig(self):
        unit = self.batch.add("", "7", "seven", usb=True, metadata={"bundle": {}, "remote": str(self.root)})
        unit["status"] = "WAIT_BOOT"
        session = Mock()
        session.action.side_effect = [{"verified": True, "serial": "seven"}, {"sha256": "wrong"}]
        with (patch.object(self.controller, "session", return_value=session), patch("rolling_qc.deploy"),
              self.assertRaisesRegex(RuntimeError, "Manual song")):
            self.controller.command("verify 7", None)
        self.assertEqual(unit["status"], "WAIT_BOOT")
        self.assertIsNone(self.batch.data["rig_unit"])

    def test_previously_verified_pcb_gets_archive_at_relay_and_opens_it_after_soak(self):
        unit = self.batch.add("", "8", "eight", usb=True, metadata={"bundle": {}, "remote": str(self.root)})
        unit["status"] = "WAIT_BOOT"
        evidence = dict(verified=True, serial="eight", job="job", after={"boot_id": "boot"})
        self.batch.update_verified("8", evidence)
        session = Mock()
        session.action.side_effect = [
            evidence, {"serial": "eight", "boot_id": "boot"}, {"sha256": manual_fixture.SHA256},
            {}, dict(status="PASS", serial="eight", elapsed_s=4, duration_s=4, max_temp_c=48, load_verified=True),
            {"ready": True, "manual_fixture": manual_fixture.SHA256},
        ]
        with (patch.object(self.controller, "session", return_value=session), patch("rolling_qc.deploy"),
              patch.object(self.controller.rig, "audio_guard"),
              patch.object(self.controller, "launch", side_effect=lambda identifier, work: work(threading.Event())),
              patch("rolling_qc.phase1", return_value=(True, 4, "passed", True))):
            self.controller.command("relay 8", None)
            self.assertEqual(unit["status"], "WAIT_SWAP")
            self.assertEqual(session.action.call_args.args[0], "stage-manual")
            self.controller.command("swap 8", None)
        self.assertEqual(unit["status"], "WAIT_MANUAL")
        session.action.assert_called_with("manual-ready", self.root, "eight", token=manual_fixture.SHA256)
        self.assertEqual(unit["manual_ready"]["manual_fixture"], manual_fixture.SHA256)

    def test_manual_archive_opens_only_after_soak_and_preserves_unrelated_data(self):
        data = self.root / "data"
        data.mkdir()
        (data / "unrelated").write_text("untouched")
        incoming = self.root / (manual_fixture.NAME + ".part")
        incoming.write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "checksum"):
            manual_fixture.stage(self.root)
        incoming.write_bytes(manual_fixture.ARCHIVE.read_bytes())
        receipt = manual_fixture.stage(self.root)
        self.assertEqual(receipt["files"], 23)
        owner = self.root / "owner.json"
        atomic_json(owner, {"run_id": "test"})
        atomic_json(self.root / "state.json", {"restored": True, "serial": "unit", "backup": "pre-qc.zip"})
        with (patch.object(device, "ROOT", data), patch.object(device, "OWNER", owner),
              patch.object(device, "healthy", return_value=False), patch.object(device, "start_houston") as start):
            for status, serial in [("FAIL", "unit"), ("PASS", "wrong")]:
                atomic_json(self.root / "thermal-summary.json", {"serial": serial, "status": status})
                with self.assertRaisesRegex(RuntimeError, "Thermal"):
                    device.manual_ready(self.root, "test", "unit", receipt["sha256"])
            start.assert_not_called()
            self.assertFalse((data / "songs").exists())
            atomic_json(self.root / "thermal-summary.json", {"serial": "unit", "status": "PASS"})
            ready = device.manual_ready(self.root, "test", "unit", receipt["sha256"])
            self.assertEqual(ready["manual_fixture"], receipt["sha256"])
            start.assert_called_once()
        self.assertFalse(owner.exists())
        self.assertEqual((data / "unrelated").read_text(), "untouched")
        self.assertFalse(manual_fixture.plan(self.root, data))
        song = json.loads((data / "songs/manual.json").read_text())
        jam = json.loads((data / "objects/jam-state.json").read_text())["payload"]
        self.assertEqual(jam["songId"], song["id"])
        self.assertEqual(len(song["data"]), 5)
        routes = []
        for reference in song["data"]:
            preset = (data / "songs" / reference).resolve()
            document = json.loads(preset.read_text())
            self.assertTrue((data / "pedalboards" / document["metadata"]["board_reference"]["relative_path"]).is_file())
            self.assertTrue(all((preset.parent / name).is_file() for name in document["data"]))
            route = json.loads((preset.parent / "fw/firmware.json").read_text())
            routes.append((route["bus_a_input"], route["loop_6_bypass"], route["loop_7_bypass"]))
        self.assertEqual(routes, [(1, False, False), (1, True, False), (1, False, True),
                                  (1, True, True), (2, True, True)])

    def test_manual_archive_conflicts_and_symlinks_are_caught_before_writes(self):
        data = self.root / "data"
        (self.root / manual_fixture.NAME).write_bytes(manual_fixture.ARCHIVE.read_bytes())
        atomic_json(data / "songs/manual.json", {"name": "existing song"})
        with self.assertRaisesRegex(ValueError, "conflicts"):
            manual_fixture.plan(self.root, data)
        self.assertFalse((data / "presets").exists())
        (data / "presets").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            manual_fixture.plan(self.root, data)
        self.assertFalse((self.root / "manual-1").exists())

    def test_copy_install_and_verify_while_another_board_runs_relays(self):
        first = self.batch.add("dev@192.168.1.34", "PCB-006", "six")
        volume = usb.Volume(Path("/dev/test"), "seven", self.root)
        session = Mock()
        result = dict(serial="seven", verified=True, job="job", after={"boot_id": "boot"})
        def action(name, *args, **kwargs):
            return {"update-start": {"job": "job"}, "update-status": {"state": "succeeded", "rebootRequired": True},
                    "update-reboot": {}, "update-verify": result, "stage-manual": {"sha256": manual_fixture.SHA256},
                    "inspect": {"serial": "seven", "boot_id": "boot"}}[name]
        session.action.side_effect = action
        with (patch.object(usb, "bundle_info", return_value={"version": "test"}),
              patch.object(usb, "discover", side_effect=[volume, None]),
              patch.object(usb, "transfer", return_value="sha"), patch("rolling_qc.deploy"),
              patch.object(self.controller, "session", return_value=session),
              patch.object(self.controller, "launch", side_effect=lambda identifier, work: work(threading.Event())),
              patch.object(self.controller.rig, "audio_guard") as audio,
              patch("rolling_qc.phase1", return_value=(True, 12, "passed", True)) as phase1):
            self.controller.command("add", None)
            second = self.batch.unit("7")
            self.assertEqual(second["status"], "WAIT_CONNECT")
            self.controller.command("connect", None)
            self.assertEqual(second["status"], "WAIT_BOOT")
            self.controller.command("verify", None)
            self.assertEqual(second["status"], "WAIT_RIG")
            self.assertEqual(second["manual_fixture"]["sha256"], manual_fixture.SHA256)
            session.upload.assert_called_once_with(manual_fixture.ARCHIVE,
                                                   Path(second["remote"]) / (manual_fixture.NAME + ".part"))
            with self.assertRaisesRegex(ValueError, "PCB-006"):
                self.controller.command("relay 7", None)
            self.assertEqual(self.batch.data["rig_unit"], first["id"])
            self.assertEqual(first["status"], "PHASE1")
            self.batch.phase1_done(first["id"], True, 15, "ok", True)
            with self.assertRaisesRegex(ValueError, "PCB-006"):
                self.controller.command("relay", None)
            audio.assert_not_called()
            phase1.assert_not_called()
            self.assertEqual(self.controller.default_unit("swap"), first["id"])
            self.batch.swap(first["id"])
            self.controller.command("relay 7", None)
            phase1.assert_called_once()
            self.assertEqual(self.batch.data["rig_unit"], second["id"])
            self.assertEqual((first["status"], second["status"]), ("SOAK", "WAIT_SWAP"))

    def test_usb_failure_and_retry_leave_the_relay_owner_untouched(self):
        first = self.batch.add("dev@192.168.1.34", "PCB-006", "six")
        second = self.batch.add("", "", "seven", usb=True)
        with patch.object(usb, "discover") as discover:
            with self.assertRaisesRegex(ValueError, "PCB-007"):
                self.controller.command("add", None)
            discover.assert_not_called()
        self.controller.phase0_failed(second, "copy failed")
        with (patch.object(usb, "bundle_info", return_value={}),
              patch.object(usb, "discover", return_value=usb.Volume(Path("/dev/test"), "seven", self.root)),
              patch.object(usb, "transfer", return_value="sha"),
              patch.object(self.controller, "launch", side_effect=lambda identifier, work: work(threading.Event()))):
            self.controller.command("retry 7", None)
        self.assertEqual(self.batch.unit("7")["status"], "WAIT_CONNECT")
        self.assertEqual(self.batch.data["rig_unit"], first["id"])

    def test_relay_retry_requires_cleanup_and_same_verified_boot_then_keeps_the_failed_attempt(self):
        first = self.batch.add("dev@192.168.1.34", "PCB-006", "six", usb=True,
                               metadata={"remote": "/data/artemis/qc/qc-test-U001", "bundle": {"name": "approved"}})
        first["status"] = "WAIT_BOOT"
        evidence = dict(verified=True, job="installed", serial="six", after={"boot_id": "one"})
        self.batch.update_verified("6", evidence)
        inspection = dict(serial="six", boot_id="one", backend_sha256="original")
        self.batch.start_relay("6", inspection)
        self.batch.phase1_done(first["id"], False, 580, "restore failed", False)
        session = Mock()
        with (patch.object(self.controller, "session", return_value=session),
              patch.object(self.controller.rig, "audio_guard"), patch("rolling_qc.deploy") as deploy,
              patch.object(self.controller, "launch", side_effect=lambda identifier, work: work(threading.Event())),
              patch("rolling_qc.phase1", return_value=(True, 581, "647/647 passed", True)) as phase1):
            with self.assertRaisesRegex(ValueError, "cleaned-up"):
                self.controller.command("retry-relay 6", None)
            session.action.assert_not_called()
            first["cleanup_ok"] = True
            for changes in ({"boot_id": "two"}, {"backend_sha256": "other"}):
                session.action.side_effect = [{**evidence, "after": {"boot_id": changes.get("boot_id", "one")}},
                                             {**inspection, **changes}]
                with self.assertRaisesRegex(ValueError, "Boot or software changed"):
                    self.controller.command("retry-relay 6", None)
            deploy.assert_not_called()
            phase1.assert_not_called()
            self.assertEqual(self.batch.data["rig_unit"], first["id"])
            session.action.side_effect = [evidence, inspection, {"sha256": manual_fixture.SHA256}]
            self.controller.command("retry-relay 6", None)
            phase1.assert_called_once()
            self.assertEqual(phase1.call_args.args[1].name, "qc-test-U002")
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit("U001")["phase1"], "FAIL")
        self.assertEqual(loaded.unit("6")["status"], "WAIT_SWAP")
        self.assertEqual(loaded.unit("6")["phase0_from"], "U001")
        self.assertEqual(loaded.unit("6")["manual_fixture"]["sha256"], manual_fixture.SHA256)
        self.assertEqual(loaded.unit("6")["phase1_seconds"], 581)
        self.assertEqual(loaded.next_label(), "PCB-007")

    def test_resume_old_usb_reservation_and_multiple_waiting_units(self):
        first = self.batch.add("", "", "a", usb=True)
        first["status"] = "WAIT_CONNECT"
        self.batch.data["rig_unit"] = first["id"]
        self.batch.save()
        loaded = Batch(self.batch.directory, resume=True)
        self.assertIsNone(loaded.data["rig_unit"])
        self.assertEqual(loaded.unit("1")["status"], "WAIT_CONNECT")
        loaded.add("", "", "b", usb=True)
        for number, serial in (("1", "a"), ("2", "b")):
            loaded.update(number, status="WAIT_BOOT")
            loaded.update_verified(number, dict(serial=serial, verified=True))
        resumed = Batch(loaded.directory, resume=True)
        controller = Controller(resumed, "Test")
        with self.assertRaisesRegex(ValueError, "PCB-001, PCB-002"):
            controller.command("relay", None)
        self.assertEqual(resumed.unit("1")["status"], "WAIT_RIG")
        self.assertIsNone(resumed.data["rig_unit"])

    def test_reset_never_runs_from_a_stale_or_unguarded_command(self):
        unit = self.batch.add("dev@192.168.1.20", "", "serial")
        with patch.object(self.controller, "session") as session:
            for command in ("reset 1", "confirm-reset 1 abc123"):
                with self.assertRaises(ValueError):
                    self.controller.command(command, None)
            session.assert_not_called()
        with self.assertRaises(ValueError):
            self.batch.begin_reset(unit["id"], "User")
        self.assertEqual(unit["phase4"], "PENDING")

    def test_completed_units_only_visible_in_history(self):
        rows = [{"id": "U001", "serial": "A", "status": "FAIL"},
                {"id": "U002", "serial": "A", "status": "PASS"}]
        self.assertEqual(display_units(rows), [])
        self.assertEqual(display_units(rows, True), rows)

    def test_volume_ambiguity_and_cross_device_writes_rejected(self):
        disk = dict(path="/dev/fake", type="disk", tran="usb", fstype="exfat", label="ARTEMIS", ro=False, mountpoints=[])
        with patch.object(usb, "usb_serial", return_value="1234567890abcdef"), patch.object(usb.subprocess, "check_output") as output:
            output.return_value = json.dumps({"blockdevices": [disk]})
            with self.assertRaises(ValueError):
                usb.discover("ffffffffffffffff")
            output.return_value = json.dumps({"blockdevices": [disk, disk]})
            with self.assertRaises(ValueError):
                usb.discover()

    def test_usb_copy_preserves_different_files_and_cleans_cancelled_partial(self):
        source = self.root / "image.raucb"
        source.write_bytes(b"new bundle")
        updates = self.root / "Updates"
        updates.mkdir()
        old = updates / source.name
        old.write_bytes(b"different")
        cancel = threading.Event()
        with self.assertRaises(ValueError):
            usb.copy_bundle(source, self.root, cancel, Mock())
        self.assertEqual(old.read_bytes(), b"different")
        old.unlink()
        cancel.set()
        with self.assertRaises(InterruptedError):
            usb.copy_bundle(source, self.root, cancel, Mock())
        self.assertFalse(list(updates.iterdir()))
        cancel.clear()
        self.assertEqual(usb.copy_bundle(source, self.root, cancel, Mock()), hashlib.sha256(b"new bundle").hexdigest())
        self.assertEqual(old.read_bytes(), b"new bundle")

    def test_only_replaceable_installers_removed_when_needed_without_backup(self):
        source = self.root / "next.raucb"
        source.write_bytes(b"new bundle")
        updates = self.root / "Updates"
        updates.mkdir()
        previous = updates / "artemis_os_standard_V1.1.0 (1).raucb"
        previous.write_bytes(bytes(2**21))
        other = updates / "notes.txt"
        other.write_text("keep")
        custom = updates / "artemis_os_custom_V1.1.0.raucb"
        custom.write_bytes(b"custom")
        usb.make_space(updates, 10, threading.Event(), Mock())
        self.assertTrue(previous.exists())
        with patch.object(usb.shutil, "disk_usage", side_effect=[Mock(free=0), Mock(free=2**21)]):
            usb.copy_bundle(source, self.root, threading.Event(), Mock())
        self.assertFalse(previous.exists())
        self.assertEqual((updates / source.name).read_bytes(), source.read_bytes())
        self.assertEqual(custom.read_bytes(), b"custom")
        self.assertFalse(list(self.root.rglob("usb-backups*")))
        self.assertEqual(other.read_text(), "keep")

    def test_wrong_usb_readback_cannot_start_the_installer(self):
        path = self.root / "Updates" / "artemis_os_sd_V1.1.1.raucb"
        path.parent.mkdir()
        path.write_bytes(b"corrupt")
        bundle = dict(name=path.name, bytes=7, version=path.stem, sha256="wrong")
        with (patch.object(service, "idle"), patch.object(service, "boot_status"), patch.object(device, "houston_path"),
              patch.object(device, "stop_houston"), patch.object(device, "api") as api,
              patch.object(device, "ensure_local_storage", return_value={"mountPoint": str(self.root)})):
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                service.start_update(self.root, bundle)
            api.assert_not_called()

    def test_verified_boot_requires_exact_manifest_new_healthy_primary_slot(self):
        bundle = dict(version="artemis_os_sd_V1.1.1", manifest_hash="hash")
        ticket = dict(serial="serial", bundle=bundle, before={"boot_id": "old", "slot": "rootfs.0"})
        atomic_json(self.root / "update-installed.json", ticket)
        good = dict(boot_id="new", slot="rootfs.1", primary="rootfs.1", health="good", **bundle)
        with (patch.object(device, "serial", return_value="serial"), patch.object(service, "idle"),
              patch.object(service, "boot_status") as status):
            for replacement in [dict(boot_id="old"), dict(slot="rootfs.0"), dict(health="bad"),
                                dict(primary="rootfs.0"), dict(manifest_hash="other"), dict(version="other")]:
                status.return_value = {**good, **replacement}
                with self.assertRaises(RuntimeError):
                    service.verify_update(self.root, bundle)
            status.return_value = good
            self.assertTrue(service.verify_update(self.root, bundle)["verified"])

    def test_lost_install_response_requires_matching_readback_and_recent_activation(self):
        bundle = dict(version="release", manifest_hash="approved", sha256="bytes")
        readback = dict(serial="serial", bundle=bundle, before={"boot_id": "old", "slot": "rootfs.0"})
        job = self.root / "update-job.json"
        atomic_json(job, dict(**readback, job="job"))
        atomic_json(self.root / "usb-readback.json", readback)
        from datetime import datetime, timezone
        stamp = datetime.fromtimestamp(job.stat().st_mtime + 5, timezone.utc).isoformat()
        boot = dict(boot_id="new", slot="rootfs.1", primary="rootfs.1", health="good", version="release",
                    manifest_hash="approved", rauc_status="ok", installed_at=stamp, activated_at=stamp)
        with (patch.object(device, "serial", return_value="serial"), patch.object(service, "idle"),
              patch.object(service, "boot_status", return_value=boot) as status,
              patch.object(device, "api", return_value={"update": {"active": False, "rebootRequired": False}})):
            recovered = service.verify_update(self.root, bundle)
            self.assertTrue(recovered["verified"] and recovered["recovered_from_rauc"])
            with self.assertRaisesRegex(RuntimeError, "already booted"):
                service.resume_update(self.root, bundle)
            self.assertFalse((self.root / "update-installed.json").exists())
            for change in (dict(installed_at="2000-01-01T00:00:00Z"), dict(activated_at=None),
                           dict(activated_at="2000-01-01T00:00:00Z"), dict(rauc_status="failed"),
                           dict(health="bad"), dict(boot_id="old"), dict(slot="rootfs.0", primary="rootfs.0"),
                           dict(manifest_hash="wrong")):
                status.return_value = {**boot, **change}
                with self.assertRaises(RuntimeError):
                    service.verify_update(self.root, bundle)
            status.return_value = boot
            atomic_json(self.root / "usb-readback.json", {**readback, "serial": "different"})
            with self.assertRaisesRegex(RuntimeError, "disagree"):
                service.verify_update(self.root, bundle)

    def test_recover_failed_update_only_with_matching_host_and_device_records(self):
        bundle = dict(version="release", manifest_hash="approved", sha256="bytes")
        unit = self.batch.add("dev@192.168.1.18", "9", "serial", usb=True,
                              metadata={"bundle": bundle, "remote": str(self.root)})
        directory = self.batch.directory / unit["id"]
        self.controller.phase0_failed(unit, "Lost SSH")
        job = dict(serial="serial", bundle=bundle, before={"boot_id": "first"}, job="job")
        atomic_json(directory / "update-job.json", job)
        atomic_json(directory / "usb-transfer.json", dict(serial="other", **bundle))
        evidence = dict(**job, verified=True, recovered_from_rauc=True, after={"boot_id": "second"})
        session = Mock()
        session.action.side_effect = [evidence, evidence, {"sha256": manual_fixture.SHA256}]
        with (patch.object(self.controller, "session", return_value=session), patch("rolling_qc.deploy"),
              patch.object(usb, "transfer") as copy):
            with self.assertRaisesRegex(ValueError, "Recovery refused"):
                self.controller.command("verify 9", None)
            self.assertEqual(unit["status"], "FAIL")
            atomic_json(directory / "usb-transfer.json", dict(serial="serial", **bundle))
            self.controller.command("verify 9", None)
            copy.assert_not_called()
        self.assertEqual(unit["status"], "WAIT_RIG")
        self.assertEqual(unit["update_recovery"]["previous_detail"], "Lost SSH")
        self.assertEqual(unit["phase1"], "PENDING")
        self.assertIsNone(self.batch.data["rig_unit"])
        self.assertEqual([c.args[0] for c in session.action.call_args_list],
                         ["update-verify", "update-verify", "stage-manual"])

    def test_unconfirmed_reset_is_never_automatically_replayed_or_passed(self):
        unit = self.batch.add("dev@192.168.1.20", "", "serial")
        unit.update(phase1="PASS", phase2="PASS", phase3="PASS", cleanup_ok=True, status="WAIT_RESET")
        self.batch.begin_reset(unit["id"], "Test")
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit("1")["status"], "RESET_CHECK")
        self.assertEqual(loaded.unit("1")["phase4"], "UNKNOWN")

    def test_drive_must_be_detached_before_install_even_if_unmounted(self):
        unit = self.batch.add("", "", "serial", usb=True)
        unit.update(status="WAIT_CONNECT")
        volume = usb.Volume(Path("/dev/test"), "serial", None)
        with patch.object(usb, "discover", return_value=volume), patch.object(self.controller, "session") as session:
            with self.assertRaisesRegex(ValueError, "Unplug"):
                self.controller.command("connect", None)
            session.assert_not_called()

    def test_wifi_reset_needs_matching_receipt_after_resume(self):
        unit = self.batch.add("dev@192.168.1.20", "", "serial", metadata={"remote": "/fixture"})
        unit.update(phase1="PASS", phase2="PASS", phase3="PASS", cleanup_ok=True, status="WAIT_RESET")
        session = Mock()
        session.action.return_value = dict(receipt_usb=True, base_locked=True, serial="serial")
        with (patch.object(self.controller, "session", return_value=session), patch("rolling_qc.deploy"),
              patch.object(self.controller, "launch", side_effect=lambda identifier, work: work(None))):
            self.controller.command("reset 1", None)
            self.assertEqual([call.args[0] for call in session.action.call_args_list], ["reset-preflight"])
            self.controller.command("confirm-reset 1 " + self.controller.reset_prompt[1], None)
            self.assertEqual(session.action.call_args.args[0], "queue-reset")
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit("1")["status"], "WAIT_RECEIPT")
        controller = Controller(loaded, "Test")
        volume = usb.Volume(Path("/dev/test"), "serial", self.root)
        receipt = self.root / "QC-RESET.json"
        evidence = dict(token="stale", serial="serial", base_locked=True, factory_reset=True, ssh_disabled=True,
                        credentials_cleared=True, wifi_cleared=True, qc_cleared=True, browser_cleared=True, storage_cleared=True)
        with (patch.object(usb, "discover", return_value=volume), patch.object(usb, "authorise_mount"),
              patch.object(usb, "mounted_volume", return_value=volume), patch.object(usb, "eject") as eject):
            atomic_json(receipt, evidence)
            with self.assertRaisesRegex(ValueError, "does not match"):
                controller.command("collect 1", lambda action: action())
            self.assertTrue(receipt.exists())
            self.assertEqual(loaded.unit("1")["status"], "RESET_CHECK")
            atomic_json(receipt, {**evidence, "token": unit["reset_token"]})
            controller.command("collect 1", lambda action: action())
            self.assertEqual(eject.call_count, 2)
        self.assertFalse(receipt.exists())
        self.assertEqual(loaded.unit("1")["status"], "PASS")

    def test_reset_detects_every_manual_fixture_file(self):
        data, mount = self.root / "data", self.root / "user-files"
        data.mkdir()
        mount.mkdir()
        with patch.object(Path, "is_mount", return_value=True), patch.object(device, "ROOT", data):
            self.assertTrue(service.storage_cleared(mount))
            for name in manual_fixture.FILES:
                atomic_json(data / name, {})
                self.assertFalse(service.storage_cleared(mount), name)
                (data / name).unlink()

    def test_reset_checks_actual_leftovers_and_removes_only_attempt_directories(self):
        access = self.root / "ssh-access"
        user_files = self.root / "user-files"
        data = self.root / "houston" / "data"
        current = self.root / "qc" / "qc-test-U001"
        for path in (access, user_files, data, current, self.root / ".ssh"):
            path.mkdir(parents=True)
        (self.root / ".ssh" / "authorized_keys").touch()
        (access / "dev.password.hash").touch()
        (user_files / "archive.zip").touch()
        (current.parent / "unrelated").touch()
        checks = dict(base_locked=True, receipt_usb=False, serial="serial", mount=str(user_files))
        with (patch.object(service, "reset_preflight", return_value=checks), patch.object(service, "ACCESS", access),
              patch.object(service.signal, "signal"), patch.object(Path, "home", return_value=self.root),
              patch.object(Path, "is_mount", return_value=True), patch.object(device, "ROOT", data),
              patch.object(device, "stop_houston"), patch.object(device, "houston_path"), patch.object(device, "api") as api,
              patch.object(service, "disable_ssh", return_value=True),
              patch.object(service, "command", side_effect=["dev L", "802-11-wireless"])):
            result = service.factory_reset(current, "a"*32)
        api.assert_called_once_with("/api/storage/factory-reset", {})
        self.assertFalse((self.root / ".ssh" / "authorized_keys").exists())
        self.assertFalse(current.exists())
        self.assertTrue((current.parent / "unrelated").exists())
        for key in ("credentials_cleared", "wifi_cleared", "storage_cleared", "qc_cleared"):
            self.assertFalse(result[key], key)

    def test_sd_reset_fallback_only_finishes_a_known_log_mount_failure(self):
        data = self.root / "houston/data"
        installed = self.root / "launchpad/webkiosk/user_archive.py"
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b"fixture")
        archive = Mock()
        archive.houston_data_dir.return_value = data
        archive.houston_root.return_value = data.parent
        archive.user_files_root.return_value = self.root / "user-files"
        busy = RuntimeError(f"[Errno 16] Device or resource busy: '{data / 'logs'}' -> 'rollback/logs'")
        storage = {"usb": {"mode": "local", "localMounted": True, "mountPoint": str(self.root / "user-files")}}
        with (patch.object(device, "ROOT", data), patch.object(device, "healthy", return_value=False),
              patch.object(device, "houston_path", return_value=data.parent), patch.object(Path, "is_mount", return_value=True),
              patch.object(sys, "path", list(sys.path)), patch.dict(sys.modules, {"qc_user_archive": archive}),
              patch.object(device, "api", side_effect=[RuntimeError("storage busy"), busy, busy, storage, {"ok": True}]) as api):
            for message in ("storage busy", "Device or resource busy"):
                with self.assertRaisesRegex(RuntimeError, message):
                    device.storage_operation("/api/storage/factory-reset", {})
                archive.reset_houston_data.assert_not_called()
            with patch.object(device, "SD_111_ARCHIVE_SHA256", hashlib.sha256(b"fixture").hexdigest()):
                device.storage_operation("/api/storage/factory-reset", {})
            archive.reset_houston_data.assert_called_once_with(full=True)
            archive.finish_factory_reset.assert_called_once_with(self.root / "config")
            self.assertEqual(api.call_args.args, ("/api/system/power", {"action": "restart-kiosk"}))
