#!/usr/bin/env python3
"""One-terminal, five-phase manufacturing QC. --plan and --check are offline."""
from __future__ import annotations

import argparse
import curses
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import sys
import threading
import time
import uuid

from rolling.hardware import (ROOT, Rig, Session, configuration,
                              deploy, phase1, source_hashes, target)
from rolling import manual_fixture, usb
from rolling.model import RESERVED_IP, MANUAL_CHECKS, Batch, atomic_json, cycle_summary, now, rename_session, session_name
from rolling.terminal import CommandLine, choose_session, display_units, explain, palette, tone, wrapped

HELP = """Commands (type and press Enter):
  add [IP] [Label]          Copy via USB while another PCB uses the audio rig
  connect 7 [IP]            After eject, unplug USB; install and reboot
  verify 7 [IP]             Check boot or recover a lost install reply, then stage Manual
  relay 7 [IP]              Start Phase 1 ONLY after wiring this PCB to the XR18
  swap [6]                  Audio/MIDI rig is unplugged; unit still powered/on LAN
                            Start its Phase 2 (or release a failed unit's rig)
  manual [6]                Unit moved to manual bench; begin Phase 3
  manual 6 pass             Sign off all checks and ≥10 cycles at the displayed minimum off-time
  mark 6 guitar pass        Also: fixed_loops, switches, leds; pass|fail [note]
  cycles 6 10 30            Record count and shortest power-off wait (seconds)
  note 6 TEXT               Record a fault, repair, or warning review
  fail 6 REASON             Fail a manual unit immediately (e.g. failed boot)
  finish 6                  Require four checks + 10 cycles; queue Phase 4
  reset 6 [IP]              Review factory reset and serial-specific confirmation
  collect 6                 Read and remove the Wi-Fi unit's reset receipt via USB
  cancel 6                  Stop an owned copy/test/load, preserving evidence
  recover 6 [IP]            Restore after an interruption; confirm the same serial
  retry 6 [IP]              Fresh USB update and full attempt after cleanup
  retry-relay 6 [IP]        Repeat Phase 1 after cleanup on the same verified boot
  retry-soak 6              Repeat only a failed soak on the same boot
  details [6]               Read the full error, progress and next action
  attempts                  Toggle open PCBs / all historical attempts
  rename NAME               Change the session display name
  help                      Show commands
  quit                      Stop active jobs safely; unfinished units stay incomplete
Up/Down: command history; Left/Right/Home/End: edit. Page Up/Down: scroll.
Use PCB-006, PCB006 or 6 for the latest attempt, U014 for a specific record.
Esc: close details/help. Open ./QC.sh to choose a saved session.
"""


class Controller:
    def __init__(self, batch, operator):
        self.batch = batch
        self.operator = operator
        self.config = batch.data["config"]
        self.rig = Rig(self.config, batch.directory)
        self.sessions = {}
        self.jobs = {}
        self.stopping = False
        self.panel = None
        self.name = session_name(batch.directory)
        self.reset_prompt = None
        self.show_attempts = False
        self.message = ("Ready. Connect the USB data cable and type add, or add IP to enable USB via SSH."
                        if not batch.data["units"] else "")
        control = batch.data.get("control_directory")
        if not control:
            control = f"/tmp/artemis-qc-{os.getuid()}-{uuid.uuid4().hex[:10]}"
            batch.data["control_directory"] = control
            batch.save()
        self.control_directory = Path(control)
        self.control_directory.mkdir(mode=0o700, exist_ok=True)

    def next_action(self, unit):
        identifier = unit["label"]
        state = unit["status"]
        if state == "USB_COPY":
            return f"{identifier}: keep USB and power connected during the copy."
        if state == "WAIT_CONNECT":
            return f"After eject, unplug USB data, then connect {identifier} [IP] to install."
        if state == "INSTALL":
            return f"{identifier}: installing. Keep power and network connected."
        if state == "WAIT_BOOT":
            return f"After reboot and firmware prompts, verify {identifier}. To resume monitoring use connect {identifier}."
        if state == "WAIT_RIG":
            owner = self.batch.data["rig_unit"]
            if owner:
                return f"{identifier} is ready. Leave {self.batch.unit(owner)['label']} on the rig until swap."
            return f"Wire {identifier} to the XR18 audio/MIDI loom, then relay {identifier}."
        if state in {"WAIT_RESET", "WAIT_RECEIPT", "RESET_CHECK"}:
            if state != "WAIT_RESET" and unit.get("receipt_usb") and not unit.get("reset_evidence"):
                return f"Connect only this unit's USB, then collect {identifier}. Do not ship until verified."
            return f"Do not ship. Use reset {identifier} [IP] to review the factory reset."
        if state == "RESETTING":
            return "Resetting. Keep power connected. Wi-Fi will disconnect when the saved profiles are erased."
        if state in {"FAIL", "INTERRUPTED"}:
            if not unit["cleanup_ok"]:
                return f"Next: recover {identifier} — restore the unit before retrying. details {identifier} shows the fault."
            if self.batch.can_verify_failed_update(unit):
                return f"If Launchpad restarted after installation, use verify {identifier} before retrying USB."
            if unit.get("restart_required"):
                return f"Device rebooted. Connect USB, then retry {identifier} for a full retest."
            if unit["phase0"] == "PASS" and unit["phase1"] == "FAIL":
                return f"Same boot and rig wiring: retry-relay {identifier}. After a repair or reboot: retry {identifier} with USB."
            if unit["phase1"] == "PASS" and unit["phase2"] == "FAIL" and unit["phase3"] == "PENDING":
                return f"Next: review details {identifier}, then retry-soak {identifier}; keep power/Ethernet connected."
            return f"Next: review details {identifier}, fix the fault, reconnect USB and retry {identifier}."
        if state == "WAIT_SWAP":
            return f"Next: unplug audio/MIDI, keep power/Ethernet, then swap {identifier} to start the heat soak."
        if state in {"WAIT_MANUAL", "MANUAL"}:
            return (f"Use manual {identifier} for the checklist. After all checks and ≥10 cycles "
                    f"(≥{self.config['power_off_seconds']}s off each), enter manual {identifier} pass.")
        if state == "SOAK":
            return f"{identifier} is soaking. Keep power and network connected. The next PCB can use USB or the free rig."
        if state == "PASS":
            return "QC and factory reset passed. Review the unit's QC.txt release record."
        return f"Leave {identifier} on the rig. You can add the next PCB using USB during Phase 1."

    def guidance(self, units):
        owner = self.batch.data["rig_unit"]
        rig = next((unit for unit in units if unit["id"] == owner), None)
        pending = [unit for unit in units if unit["status"] in {"WAIT_CONNECT", "WAIT_BOOT", "USB_COPY", "INSTALL"}]
        waiting = [unit for unit in units if unit["status"] == "WAIT_RIG"]
        actions = []
        if rig and rig["status"] == "PHASE1" and waiting and not pending:
            actions.append(self.next_action(waiting[0]))
        elif rig and (rig["status"] != "PHASE1" or not pending):
            actions.append(self.next_action(rig))
        if not owner and waiting:
            actions.append(self.next_action(waiting[0]))
        if pending:
            actions.append(self.next_action(next((unit for unit in pending if unit["status"] == "WAIT_CONNECT"), pending[-1])))
        if not actions and units:
            actions.append(self.next_action(units[-1]))
        return "\n".join(actions)

    def report_error(self, command, exc):
        reason = explain(exc)
        self.message = "Action needed: " + reason
        path = self.batch.directory / "controller-errors.jsonl"
        with path.open("a") as stream:
            stream.write(json.dumps({"at": now(), "command": command, "error": reason}) + "\n")
        self.panel = f"Command: {command}\n\n{reason}\n\nFull errors are saved in {path}."

    def details(self, identifier=None):
        if identifier is None:
            identifier = self.batch.data["rig_unit"] or (
                self.batch.data["units"][-1]["id"] if self.batch.data["units"] else None)
        if identifier is None:
            self.panel = self.message or "No units yet. Use add if USB Transfer is on, or add IP to enable it."
            return
        unit = self.batch.unit(identifier)
        identifier = unit["id"]
        directory = self.batch.directory / identifier
        phases = " | ".join(f"P{number}: {unit[f'phase{number}']}" for number in range(5))
        self.panel = (f"{unit['label']} — {identifier} — {unit['target']}\nSerial: {unit['serial']}\n"
                      f"State: {unit['status']} | {phases}\n\n"
                      f"{unit['detail']}\n\n{self.next_action(unit)}\n\nRecords: {directory}")
        if unit.get("phase0_from"):
            self.panel += f"\nUSB verified on {unit['phase0_from']}; boot rechecked before retry."
        if unit.get("manual_fixture"):
            ready = unit.get("manual_ready", {})
            status = "installed" if ready.get("manual_fixture") else ready.get("warning", "staged for after the soak")
            self.panel += f"\nManual song and pedalboard: {status}"
        if unit.get("failure_before_recovery"):
            self.panel += "\n\nBefore recovery: " + unit["failure_before_recovery"]
        if unit["warnings"]:
            self.panel += "\n\nWarnings to review:\n" + "\n".join(unit["warnings"])
        if unit["notes"]:
            self.panel += "\n\nOperator notes:\n" + "\n".join(note["text"] for note in unit["notes"])
        self.panel += "\n\nManual checklist:"
        for check, label in MANUAL_CHECKS.items():
            result = unit["manual"].get(check)
            status = ("PASS" if result["passed"] else "FAIL") if result else "NOT RECORDED"
            self.panel += f"\n{check}: {status} — {label}"
        self.panel += "\n" + cycle_summary(unit)
        for filename in ("midi.log", "calibration.log", "relay.log"):
            path = directory / filename
            if path.exists():
                self.panel += f"\n\n{filename} (last 12 lines):\n" + "\n".join(path.read_text(errors="replace").splitlines()[-12:])

    def launch(self, identifier, function):
        if identifier in self.jobs and self.jobs[identifier][0].is_alive():
            raise ValueError("That unit already has a running job.")
        cancel = threading.Event()
        def guarded():
            try:
                function(cancel)
            except Exception as exc:
                self.batch.update(identifier, status="INTERRUPTED", cleanup_ok=False,
                                  detail=f"Unexpected job error; recover before retry: {exc}")
        thread = threading.Thread(target=guarded, daemon=False)
        self.jobs[identifier] = (thread, cancel)
        thread.start()

    def login(self, identifier, address, interactive, expected=None):
        if any(other["target"] == address and other["id"] != identifier and other["status"] in RESERVED_IP
               for other in self.batch.data["units"]):
            raise ValueError("That address already belongs to another active unit. Check the device IP.")
        session = self.sessions.get(identifier)
        if session and session.target != address:
            session.close()
            session = None
        session = session or Session(address, self.control_directory / identifier)
        if not session.alive():
            interactive(session.connect)
        serial = session.run("cat", "/proc/device-tree/serial-number").strip("\x00\n").lower()
        if not serial or (expected and serial != expected.lower()):
            session.close()
            raise ValueError("SSH serial does not match this PCB. Check the IP; no operation was started.")
        self.sessions[identifier] = session
        return session, serial

    def session(self, unit, interactive, address=None):
        address = target(address, self.config) if address else unit["target"]
        if not address:
            try:
                addresses = {entry[4][0] for entry in socket.getaddrinfo("artemis0x0001.local", 22, socket.AF_INET)}
            except socket.gaierror:
                addresses = set()
            if len(addresses) != 1:
                raise ValueError("No unique Artemis address. Supply the last IP digits after the PCB number.")
            address = target(addresses.pop(), self.config)
        session, _ = self.login(unit["id"], address, interactive, unit["serial"])
        if unit["target"] != address:
            self.batch.update(unit["id"], target=address)
        return session

    def add(self, address, label, interactive, retry_of=None):
        self.batch.require_usb_free()
        address = target(address, self.config) if address else ""
        bundle = usb.bundle_info()
        previous = self.batch.unit(retry_of) if retry_of else None
        expected = previous["serial"] if previous else None
        volume = usb.discover(expected)
        if not address and not volume:
            raise ValueError("Connect Artemis USB and enable USB Transfer, or type add IP to enable it via SSH.")
        identifier = f"U{len(self.batch.data['units']) + 1:03d}"
        remote = Path("/data/artemis/qc") / (self.batch.directory.name + "-" + identifier)
        if address:
            session, serial = self.login(identifier, address, interactive, volume.serial if volume else expected)
        else:
            serial = volume.serial
        existing = next((row for row in reversed(self.batch.data["units"]) if row["serial"] == serial), None)
        if existing and existing["id"] != retry_of:
            raise ValueError(f"Already recorded as {existing['label']}. {self.next_action(existing)}")
        if not volume:
            deploy(session, remote)
            session.action("usb-enable", remote, serial)
            volume = usb.wait_volume(serial)
        if not volume.mounted and not shutil.which("udisksctl"):
            interactive(usb.authorise_mount)
        unit = self.batch.add(address, label, serial, retry_of, metadata={"remote": str(remote)}, usb=True)
        directory = self.batch.directory / identifier

        def copy(cancel):
            try:
                bundle["sha256"] = usb.transfer(volume, cancel,
                                                lambda line: self.batch.update(identifier, detail=line))
                atomic_json(directory / "usb-transfer.json", {"serial": serial, **bundle})
                detail = (f"Copy complete. Run sudo umount {shlex.quote(str(volume.mounted))} in another terminal before unplugging."
                          if volume.mounted and not shutil.which("udisksctl") else "USB ejected. Unplug USB data.")
                self.batch.update(identifier, status="WAIT_CONNECT", bundle=bundle, detail=detail)
            except Exception as exc:
                self.phase0_failed(unit, explain(exc))
        self.launch(identifier, copy)
        self.message = ""

    def phase0_failed(self, unit, reason):
        with self.batch.lock:
            self.batch.end_event(unit, 0)
            self.batch.update(unit["id"], phase0="FAIL", status="FAIL", cleanup_ok=True, detail=reason)

    def install(self, unit, interactive, address=None):
        identifier = unit["id"]
        if unit["status"] not in {"WAIT_CONNECT", "WAIT_BOOT"}:
            raise ValueError("Wait for the USB copy and ejection before connecting.")
        resume = unit["status"] == "WAIT_BOOT"
        volume = usb.discover() if not resume else None
        if volume and volume.serial == unit["serial"]:
            if volume.mounted:
                raise ValueError(f"USB still mounted. Eject {volume.mounted} before installing.")
            raise ValueError("Drive ejected. Unplug the USB data cable, keep power connected, then use connect again.")
        session = self.session(unit, interactive, address)
        remote = Path(unit["remote"])
        deploy(session, remote)
        self.batch.update(identifier, status="INSTALL", detail="Checking the previous install…" if resume else
                          "Reading back and hashing the file on Artemis…")

        def work(cancel):
            try:
                ticket = session.action("update-resume" if resume else "update-start", remote, unit["serial"],
                                        bundle=unit["bundle"])
                if ticket.get("stopped"):
                    self.phase0_failed(unit, "No live install or verified restart. Reconnect USB and retry this PCB.")
                    return
                atomic_json(self.batch.directory / identifier / "update-job.json", ticket)
                deadline = time.monotonic() + 1800
                while time.monotonic() < deadline:
                    status = session.action("update-status", remote, unit["serial"])
                    if status["state"] == "failed":
                        self.phase0_failed(unit, status["message"])
                        return
                    if status["state"] == "succeeded" and status["rebootRequired"]:
                        session.action("update-reboot", remote, unit["serial"])
                        session.close()
                        self.batch.update(identifier, status="WAIT_BOOT", detail="Restarting. Wait for Launchpad, then verify this PCB.")
                        return
                    percent = status.get("progress")
                    self.batch.update(identifier, detail=f"RAUC {percent if percent is not None else '…'}% · {status['message']}")
                    if cancel.wait(3):
                        break
                raise RuntimeError("Monitoring stopped. The device may still be installing. Keep power connected.")
            except Exception as exc:
                self.batch.update(identifier, status="WAIT_BOOT", detail=explain(exc) + " Check Launchpad before proceeding.")
        self.launch(identifier, work)

    @staticmethod
    def stage_manual(session, remote, serial, *, deployed=False):
        manual_fixture.read_archive(manual_fixture.ARCHIVE)
        # Also upgrade the per-attempt helper for units verified by an older runner.
        if not deployed:
            deploy(session, remote)
        session.upload(manual_fixture.ARCHIVE, remote / (manual_fixture.NAME + ".part"))
        receipt = session.action("stage-manual", remote, serial)
        if receipt.get("sha256") != manual_fixture.SHA256:
            raise RuntimeError("The PCB did not verify the Manual song archive. Retry this step.")
        return receipt

    def verify(self, unit, interactive, address=None):
        recovering = self.batch.can_verify_failed_update(unit)
        if unit["status"] != "WAIT_BOOT" and not recovering:
            raise ValueError("Wait for the install and reboot first.")
        session = self.session(unit, interactive, address)
        remote = Path(unit["remote"])
        directory = self.batch.directory / unit["id"]
        # The attempt may have been started by an older monitor.
        deploy(session, remote)
        evidence = session.action("update-verify", remote, unit["serial"], bundle=unit["bundle"])
        if evidence.get("verified") is not True or evidence.get("serial") != unit["serial"]:
            raise ValueError("Verify the installed update on the same PCB before staging the Manual song.")
        if recovering or evidence.get("recovered_from_rauc"):
            job = json.loads((directory / "update-job.json").read_text())
            transfer = json.loads((directory / "usb-transfer.json").read_text())
            if (not evidence.get("recovered_from_rauc") or not job.get("job")
                    or job != {key: evidence.get(key) for key in ("serial", "bundle", "job", "before")}
                    or evidence.get("bundle") != unit["bundle"]
                    or transfer != {"serial": unit["serial"], **unit["bundle"]}):
                raise ValueError("Recovery refused. The host USB and install records must match the device.")
        fixture = self.stage_manual(session, remote, unit["serial"], deployed=True)
        atomic_json(directory / "update-verified.json", evidence)
        self.batch.update_verified(unit["id"], evidence, fixture)
        self.message = f"{unit['label']}: update verified and Manual song staged for after the soak."

    def relay(self, unit, interactive, address=None, retry=False):
        if retry:
            if (unit["status"] != "FAIL" or not unit["cleanup_ok"] or unit["phase0"] != "PASS"
                    or unit["phase1"] != "FAIL" or unit["phase2"] != "PENDING"
                    or self.batch.unit(unit["label"])["id"] != unit["id"]):
                raise ValueError("Only the latest cleaned-up Phase 1 failure with a verified USB update can retry relays.")
        elif unit["status"] != "WAIT_RIG":
            raise ValueError("Complete the USB update and verify this PCB before starting Phase 1.")
        if not retry or self.batch.data["rig_unit"] != unit["id"]:
            self.batch.require_rig_free()
        session = self.session(unit, interactive, address)
        remote = Path(unit["remote"])
        origin = self.batch.unit(unit.get("phase0_from", unit["id"]))
        evidence = session.action("update-verify", Path(origin["remote"]), unit["serial"], bundle=unit["bundle"])
        information = session.action("inspect", remote)
        if (information["serial"] != unit["serial"] or evidence.get("verified") is not True
                or evidence.get("serial") != unit["serial"] or not evidence.get("job")
                or evidence.get("job") != unit["update_evidence"].get("job")
                or evidence.get("after", {}).get("boot_id") != information["boot_id"]):
            raise ValueError("Device or installed update changed while waiting for the rig. Check this PCB.")
        if retry and any(not information.get(key) or information[key] != unit["inspection"].get(key)
                         for key in ("boot_id", "backend_sha256")):
            raise ValueError("Boot or software changed. Reconnect USB and use retry for a full attempt.")
        self.rig.audio_guard()
        if retry:
            previous = unit["id"]
            identifier = f"U{len(self.batch.data['units']) + 1:03d}"
            remote = remote.parent / (self.batch.directory.name + "-" + identifier)
            fixture = self.stage_manual(session, remote, unit["serial"])
            with self.batch.lock:
                if self.batch.data["rig_unit"] == previous:
                    self.batch.swap(previous)
                unit = self.batch.add(unit["target"], unit["label"], unit["serial"], retry_of=previous,
                                      metadata={"remote": str(remote), "inspection": information,
                                                "phase0": "PASS", "phase0_from": origin["id"],
                                                "bundle": unit["bundle"], "update_evidence": evidence,
                                                "manual_fixture": fixture})
            self.sessions.pop(previous, None)
            self.sessions[identifier] = session
        else:
            if not unit.get("manual_fixture"):
                fixture = self.stage_manual(session, remote, unit["serial"])
                self.batch.update(unit["id"], manual_fixture=fixture)
            self.batch.start_relay(unit["id"], information)
        directory = self.batch.directory / unit["id"]
        def work(cancel):
            if retry:
                atomic_json(directory / "update-verified.json", {**evidence, "phase0_from": origin["id"]})
            atomic_json(directory / "inspection.json", information)
            result = phase1(session, remote, directory, unit["serial"], self.rig, cancel,
                            lambda line: self.batch.update(unit["id"], detail=line))
            self.batch.phase1_done(unit["id"], *result)
        self.launch(unit["id"], work)
        self.message = ""

    def soak(self, identifier, interactive, retry=False):
        unit = self.batch.unit(identifier)
        if retry and unit.get("restart_required"):
            raise ValueError(f"This PCB rebooted. Connect USB, then retry {unit['label']} for a full test.")
        if not retry and self.batch.data["rig_unit"] != identifier:
            raise ValueError(f"{unit['label']} is not on the rig. " + self.next_action(unit))
        if identifier in self.jobs and self.jobs[identifier][0].is_alive():
            raise ValueError("Wait for this unit's current worker to finish cleanup before acknowledging swap.")
        if unit["status"] == "FAIL" and not retry:
            self.batch.swap(identifier)
            self.message = f"{unit['label']}: failed unit released from the rig; no soak started."
            return
        session = self.session(unit, interactive)
        remote = Path(unit["remote"])
        directory = self.batch.directory / identifier
        if retry:
            if (unit["status"] != "FAIL" or unit["phase1"] != "PASS" or unit["phase2"] != "FAIL"
                    or not unit["cleanup_ok"] or unit["phase3"] != "PENDING"):
                raise ValueError("Only a failed, stopped soak after a passed Phase 1 can be retried independently.")
            archive = directory / "thermal-attempts" / f"{len(unit.get('thermal_history', []))+1:03d}"
            archive.mkdir(parents=True, exist_ok=True)
            for path in directory.glob("thermal*"):
                if path.is_file():
                    path.replace(archive / path.name)
            deploy(session, remote)
            self.batch.retry_soak(identifier, archive)
        elif not self.batch.swap(identifier):
            self.message = f"{unit['label']}: failed unit released from the rig; no soak started."
            return

        def work(cancel):
            result = {"status": "FAIL", "serial": unit["serial"], "duration_s": unit["phase1_seconds"],
                      "reason": "Soak incomplete", "load_verified": False}
            confirmed_stopped = False
            try:
                atomic_json(directory / "thermal-source-hashes.json", source_hashes())
                session.action("thermal-retry" if retry else "thermal-start", remote,
                               unit["serial"], unit["phase1_seconds"])
                started = time.monotonic()
                cancel_sent = False
                while True:
                    if cancel.is_set() and not cancel_sent:
                        session.action("thermal-cancel", remote, unit["serial"])
                        cancel_sent = True
                    result = session.action("thermal-status", remote, unit["serial"])
                    atomic_json(directory / "thermal-progress.json", result)
                    if result["status"] != "RUNNING":
                        confirmed_stopped = True
                        break
                    elapsed = result.get("elapsed_s", 0)
                    temp = result.get("temp_c")
                    detail = f"Soak {elapsed:.0f}/{unit['phase1_seconds']}s"
                    if temp is not None:
                        detail += f" · {temp:.1f} C · peak {result['max_temp_c']:.1f} C"
                    self.batch.update(identifier, detail=detail, thermal_progress=result)
                    if time.monotonic() - started > unit["phase1_seconds"] + 60:
                        raise RuntimeError("Soak exceeded its duration plus watchdog allowance.")
                    time.sleep(2)
                for filename in ("thermal.jsonl", "thermal-summary.json", "thermal-console.log"):
                    session.download(remote / filename, directory / filename)
                if result["status"] == "PASS":
                    digest = (unit.get("manual_fixture") or {}).get("sha256")
                    ready = session.action("manual-ready", remote, unit["serial"], token=digest)
                    if ready.get("ready") is not True:
                        raise RuntimeError("Houston did not confirm readiness for the manual bench.")
                    if digest and ready.get("manual_fixture") != digest:
                        warning = ready.get("warning") or "Manual song unconfirmed. Set up the manual checks by hand."
                        result.setdefault("warnings", []).append(warning)
                        result["reason"] = "Soak passed. " + warning
                    elif digest:
                        result["reason"] = "Soak passed. Open Manual in Jam and check both inputs and fixed loops."
                    self.batch.update(identifier, manual_ready=ready)
                else:
                    session.action("release", remote, unit["serial"])
            except Exception as exc:
                result = {**result, "status": "FAIL", "load_verified": False, "reason": str(exc)}
                try:
                    session.action("thermal-cancel", remote, unit["serial"])
                except Exception:
                    pass  # The device-local lease expires independently after 30 seconds.
                self.batch.update(identifier, cleanup_ok=False)
            finally:
                result["stop_confirmed"] = confirmed_stopped
                atomic_json(directory / "thermal-controller-result.json", result)
                self.batch.soak_done(identifier, result)
        self.launch(identifier, work)
        self.message = ""

    def recover(self, identifier, interactive, address=None):
        unit = self.batch.unit(identifier)
        if unit["status"] not in {"FAIL", "INTERRUPTED"}:
            raise ValueError("Recover is only for failed/interrupted units.")
        if unit["cleanup_ok"]:
            raise ValueError("Cleanup is already confirmed. " + self.next_action(unit))
        if identifier in self.jobs and self.jobs[identifier][0].is_alive():
            raise ValueError("Wait for the current job to stop.")
        soak_only = unit["phase1"] == "PASS" and unit["phase2"] == "FAIL"
        if not soak_only and self.batch.data["rig_unit"] not in {None, identifier}:
            raise ValueError("Another unit owns the rig. Recover after its swap acknowledgement.")
        session = self.session(unit, interactive, address)
        remote = Path(unit["remote"])
        directory = self.batch.directory / identifier
        if not soak_only:
            self.batch.data["rig_unit"] = identifier
        self.batch.update(identifier, failure_before_recovery=unit.get("failure_before_recovery", unit["detail"]),
                          detail="Recovering the recorded PCB. Wait for cleanup.")

        def work(_cancel):
            try:
                # A previous soak may be finishing its lease-triggered shutdown.
                present = session.run("test", "-f", str(remote / "thermal-start.json"))
            except Exception:
                present = None
            try:
                if not soak_only:
                    deploy(session, remote)
                if present is not None:
                    session.action("thermal-cancel", remote, unit["serial"])
                    deadline = time.monotonic() + 45
                    while True:
                        result = session.action("thermal-status", remote, unit["serial"])
                        if result["status"] != "RUNNING":
                            for filename in ("thermal.jsonl", "thermal-summary.json"):
                                session.download(remote / filename, directory / filename)
                            break
                        if time.monotonic() > deadline:
                            raise RuntimeError("Soak stop not confirmed. Keep unit isolated; retry recovery later.")
                        time.sleep(1)
                result = session.action("restore", remote, unit["serial"])
                atomic_json(directory / "device-recovered.json", result)
                session.action("release", remote, unit["serial"])
                if soak_only:
                    info = session.action("inspect", remote)
                    changed = any(info.get(key) != unit["inspection"].get(key) for key in ("boot_id", "backend_sha256"))
                    self.batch.update(identifier, status="FAIL", cleanup_ok=True, restart_required=changed,
                                      detail="Soak stopped. Full retest required after reboot or software change." if changed
                                      else "Soak safely stopped. Review details before retrying.")
                    return
                # Never change the shared mixer while another unit is using the rig.
                if self.batch.data["rig_unit"] not in {None, identifier}:
                    raise RuntimeError("Another unit owns the rig; retry mixer recovery after its swap.")
                self.rig.ensure_network(unit["target"].split("@")[1])
                self.rig.restore(directory)
                self.batch.update(identifier, status="FAIL", cleanup_ok=True,
                                  detail="Recovered original state. Failed/incomplete evidence retained.")
            except Exception as exc:
                self.batch.update(identifier, cleanup_ok=False, detail="Recovery needed: " + str(exc))
        self.launch(identifier, work)

    def reset(self, unit, address, interactive):
        if unit["status"] == "WAIT_RECEIPT":
            raise ValueError("Reset already requested. Use collect with this PCB's USB drive. Do not repeat the erase.")
        if unit["status"] not in {"WAIT_RESET", "RESET_CHECK"}:
            raise ValueError("Pass both automated tests and finish the manual checklist before reset.")
        session = self.session(unit, interactive, address)
        remote = Path(unit["remote"])
        deploy(session, remote)
        checks = session.action("reset-preflight", remote, unit["serial"])
        code = uuid.uuid4().hex[:6]
        self.reset_prompt = (unit["id"], code, checks, time.monotonic()+120)
        mode = ("Wi-Fi will disconnect. Attach this PCB by USB after reset and use collect to verify the receipt."
                if checks["receipt_usb"] else "Keep Ethernet connected for the reset receipt.")
        self.panel = (f"Factory Reset — {unit['label']} · {unit['target']} · serial {unit['serial']}\n\n"
                      "This erases Houston data, archives, USB files, Wi-Fi, Bluetooth pairings, QC files, SSH keys and "
                      "the configured password. It disables SSH and retires any legacy dev password.\n\n"
                      f"{mode}\n\nCheck the physical PCB. To erase this unit within two minutes, type:\n"
                      f"confirm-reset {unit['label']} {code}\n\nEscape cancels.")

    def confirm_reset(self, unit, code, interactive):
        prompt = self.reset_prompt
        self.reset_prompt = None
        if (not prompt or prompt[:2] != (unit["id"], code) or time.monotonic() > prompt[3]
                or unit["status"] not in {"WAIT_RESET", "RESET_CHECK"}):
            raise ValueError("No matching reset confirmation. Review reset for this PCB again.")
        checks = prompt[2]
        session = self.session(unit, interactive)
        remote = Path(unit["remote"])
        if session.action("reset-preflight", remote, unit["serial"]) != checks:
            raise ValueError("Device conditions changed. Review reset again.")
        if not checks["base_locked"]:
            interactive(lambda: session.lock_legacy_password(unit["serial"]))
        identifier = unit["id"]
        token = uuid.uuid4().hex
        self.batch.update(identifier, reset_token=token, receipt_usb=checks["receipt_usb"])
        self.batch.begin_reset(identifier, self.operator)

        def work(_cancel):
            try:
                if checks["receipt_usb"]:
                    session.action("queue-reset", remote, unit["serial"], token=token)
                    self.batch.update(identifier, status="WAIT_RECEIPT", reset_evidence=None,
                                      detail="Reset queued. Wait for Launchpad, connect USB and collect the receipt.")
                else:
                    evidence = session.action("factory-reset", remote, unit["serial"], token=token)
                    atomic_json(self.batch.directory / identifier / "reset-receipt.json", evidence)
                    self.batch.reset_result(identifier, evidence, "Incomplete factory reset evidence. Do not ship.")
            except Exception as exc:
                self.batch.reset_result(identifier, None, "Reset unconfirmed. Do not ship. " + explain(exc))
            finally:
                session.close()
        self.launch(identifier, work)

    def collect(self, unit, interactive):
        if unit["status"] not in {"WAIT_RECEIPT", "RESET_CHECK"} or not unit.get("receipt_usb"):
            raise ValueError("This PCB has no pending USB reset receipt.")
        self.batch.require_usb_free()
        volume = usb.discover(unit["serial"])
        if volume is None:
            raise ValueError("Wait for Launchpad, connect only this PCB over USB and enable USB Transfer if needed.")
        if not shutil.which("udisksctl"):
            interactive(usb.authorise_mount)
        try:
            evidence = usb.collect_receipt(volume, unit, self.batch.directory / unit["id"])
        except Exception as exc:
            self.batch.reset_result(unit["id"], None, "Reset unverified. Check the unit before retrying. " + explain(exc))
            raise
        self.batch.reset_result(unit["id"], evidence, "Factory reset verification failed. Do not ship.")
        self.message = f"{unit['label']}: {unit['status']}. USB ejected. Unplug USB and disable USB Transfer in Launchpad."

    def default_unit(self, command):
        if command == "swap":
            if not self.batch.data["rig_unit"]:
                raise ValueError("The audio/MIDI rig is free. Wire a verified PCB and use relay PCB.")
            return self.batch.data["rig_unit"]
        status = {"connect": "WAIT_CONNECT", "verify": "WAIT_BOOT",
                  "relay": "WAIT_RIG", "manual": "WAIT_MANUAL"}[command]
        ready = [unit for unit in self.batch.data["units"] if unit["status"] == status]
        if not ready and command == "connect":
            ready = [unit for unit in self.batch.data["units"] if unit["status"] == "WAIT_BOOT"]
        if len(ready) != 1:
            waiting = ", ".join(unit["label"] for unit in ready) or "none"
            raise ValueError(f"Specify a PCB, e.g. {command} 7. Waiting: {waiting}")
        return ready[0]["id"]

    def command(self, text, interactive):
        parts = shlex.split(text)
        if not parts:
            return
        command, *args = parts
        self.message = ""
        self.panel = None
        if self.stopping:
            raise ValueError("Stopping jobs and restoring; no new commands accepted.")
        if command != "confirm-reset":
            self.reset_prompt = None
        if not args and command in {"swap", "manual", "connect", "verify", "relay"}:
            args.append(self.default_unit(command))
        if args and command in {"connect", "verify", "relay", "swap", "manual", "mark", "cycles", "note", "fail", "finish",
                                 "recover", "retry", "retry-relay", "retry-soak", "reset", "confirm-reset", "collect", "cancel"}:
            unit = self.batch.unit(args[0])
            args[0] = unit["id"]
            if command not in {"cancel", "note"} and unit["id"] in self.jobs and self.jobs[unit["id"]][0].is_alive():
                raise ValueError(f"{unit['label']} is busy. Wait for its current step to finish.")
        if command in {"help", "?"}:
            self.panel = HELP
        elif command == "details" and len(args) <= 1:
            self.details(args[0].upper() if args else None)
        elif command == "attempts" and not args:
            self.show_attempts = not self.show_attempts
            self.message = ("Showing all attempts; earlier results remain unchanged." if self.show_attempts
                            else "Showing open PCBs. Type attempts to see full history.")
        elif command == "rename" and args:
            rename_session(self.batch.directory, " ".join(args))
            self.name = session_name(self.batch.directory)
            self.message = f"Session renamed to {self.name}."
        elif command == "add":
            self.add(args[0] if args else "", " ".join(args[1:]), interactive)
        elif command in {"connect", "verify", "relay", "retry-relay", "reset"} and 1 <= len(args) <= 2:
            address = args[1] if len(args) == 2 else None
            if command == "connect":
                self.install(unit, interactive, address)
            elif command == "verify":
                self.verify(unit, interactive, address)
            elif command in {"relay", "retry-relay"}:
                self.relay(unit, interactive, address, retry=command == "retry-relay")
            else:
                self.reset(unit, address, interactive)
        elif command == "confirm-reset" and len(args) == 2:
            self.confirm_reset(unit, args[1], interactive)
        elif command == "collect" and len(args) == 1:
            self.collect(unit, interactive)
        elif command == "swap" and len(args) == 1:
            self.soak(args[0].upper(), interactive)
        elif command == "retry-soak" and len(args) == 1:
            self.soak(args[0].upper(), interactive, retry=True)
        elif command == "manual" and len(args) == 2 and args[1].lower() == "pass":
            self.batch.manual_pass(unit["id"], self.operator)
            self.message = f"{unit['label']}: Phase 3 passed. {cycle_summary(unit)} Factory reset still required."
        elif command == "manual" and len(args) == 1:
            if unit["status"] == "MANUAL":
                self.details(unit["id"])
                return
            self.batch.manual_start(args[0].upper())
            self.details(unit["id"])
        elif command == "mark" and len(args) >= 3:
            self.batch.mark(args[0].upper(), args[1], args[2], " ".join(args[3:]), self.operator)
            self.message = f"{unit['label']}: {args[1]} recorded {args[2].upper()}."
        elif command == "cycles" and len(args) == 3:
            self.batch.cycles(args[0].upper(), int(args[1]), float(args[2]), self.operator)
            self.message = f"{unit['label']}: {args[1]} completed power cycles recorded; shortest off-time {args[2]} seconds."
        elif command == "note" and len(args) >= 2:
            self.batch.note(args[0].upper(), " ".join(args[1:]), self.operator)
            self.message = f"{unit['label']}: note saved."
        elif command == "fail" and len(args) >= 2:
            self.batch.manual_fail(args[0].upper(), " ".join(args[1:]), self.operator)
        elif command == "finish" and len(args) == 1:
            self.batch.finish(args[0].upper())
            self.message = f"{unit['label']}: {self.next_action(unit)}"
        elif command == "cancel" and len(args) == 1:
            if unit["status"] == "RESETTING":
                raise ValueError("Factory reset cannot be interrupted. Leave power connected until verified.")
            if unit["status"] in {"WAIT_CONNECT", "WAIT_RIG"}:
                if unit["status"] == "WAIT_RIG":
                    self.batch.update(unit["id"], status="FAIL", cleanup_ok=True, detail="Operator cancelled before Phase 1.")
                else:
                    self.phase0_failed(unit, "Cancelled before install. Eject any mounted drive before unplugging USB.")
                return
            job = self.jobs.get(args[0].upper())
            if not job or not job[0].is_alive():
                raise ValueError("No active job for this unit.")
            job[1].set()
            self.message = ("Monitoring stopped; RAUC continues on the device. Keep power connected and use connect to resume."
                            if unit["status"] == "INSTALL" else "Cancellation requested; wait for cleanup before swapping.")
        elif command == "recover" and 1 <= len(args) <= 2:
            self.recover(args[0], interactive, args[1] if len(args) == 2 else None)
        elif command == "retry" and 1 <= len(args) <= 2:
            unit = self.batch.unit(args[0].upper())
            if unit["status"] != "FAIL" or not unit["cleanup_ok"]:
                raise ValueError("Recover first; only a cleaned-up FAIL may be retried.")
            if unit["id"] in self.jobs and self.jobs[unit["id"]][0].is_alive():
                raise ValueError("Cleanup is still finishing. Wait a moment, then retry.")
            if self.batch.data["rig_unit"] == unit["id"]:
                # Retrying the same physical unit requires no pretend cable swap.
                self.batch.swap(unit["id"])
            self.add(args[1] if len(args) == 2 else unit["target"], unit["label"], interactive, retry_of=unit["id"])
        elif command in {"quit", "q"} and not args:
            self.stop()
        else:
            raise ValueError("Unknown command or arguments. Type help.")

    def stop(self):
        self.stopping = True
        self.message = "Stopping active jobs and restoring. Leave power and network connected."
        for thread, cancel in self.jobs.values():
            if thread.is_alive():
                cancel.set()

    def running(self):
        return any(thread.is_alive() for thread, _ in self.jobs.values())

    def close(self):
        self.stop()
        while self.running():
            time.sleep(.2)
        errors = []
        for session in self.sessions.values():
            try:
                session.close()
            except Exception as exc:
                errors.append(str(exc))
        try:
            self.rig.restore_network()
        except Exception as exc:
            errors.append("Restore the host Wi-Fi manually: " + str(exc))
        self.batch.data["shutdown_errors"] = errors
        self.batch.save()
        return errors


def dashboard(screen, controller):
    curses.curs_set(1)
    styles = palette()
    screen.timeout(100)
    editor = CommandLine(controller.batch.data.get("command_history", []))
    offset = 0
    panel_offset = 0
    last_unit = None

    def write(y, x, text, attribute=0):
        height, width = screen.getmaxyx()
        if 0 <= y < height and x < width - 1:
            try:
                screen.addnstr(y, x, str(text).replace("\n", " "), width - x - 1, attribute)
            except curses.error:
                pass

    def interactive(function):
        curses.def_prog_mode()
        curses.endwin()
        try:
            print("\nQC authentication · enter the password for the account shown at the prompt.")
            function()
        finally:
            curses.reset_prog_mode()
            screen.refresh()

    while not controller.stopping or controller.running():
        screen.erase()
        height, width = screen.getmaxyx()
        with controller.batch.lock:
            units = display_units(json.loads(json.dumps(controller.batch.data["units"])), controller.show_attempts)
            owner = controller.batch.data["rig_unit"]
            rig = controller.batch.unit(owner)["label"] if owner else "Free"
            copying = controller.batch.usb_owner()
            usb_label = copying["label"] if copying else "Idle"
            next_label = controller.batch.next_label()
        write(0, 0, f"Artemis  /  {controller.name}", styles["title"])
        write(1, 0, f"XR18: {rig}   USB copy: {usb_label}   Next PCB: {next_label}   Power off: {controller.config['power_off_seconds']}s",
              styles["working" if owner or copying else "pass"])
        visible = max(1, (height - 10) // 4)
        if units and units[-1]["id"] != last_unit:
            offset = max(0, len(units)-visible)
            last_unit = units[-1]["id"]
        offset = min(offset, max(0, len(units) - visible))
        view = "All Attempts" if controller.show_attempts else "Open PCBs"
        write(2, 0, f"{view}  {min(offset+1, len(units))}–{min(len(units),offset+visible)} of {len(units)}"
              "    0 USB · 1 Relay/MIDI · 2 Soak · 3 Manual · 4 Reset", styles["muted"])
        if not units:
            write(4, 0, "Rig ready. Connect a pedal and type add or add IP.", styles["instruction"])
        span = max(1, time.time() - controller.batch.data["epoch"])
        for index, unit in enumerate(units[offset:offset + visible]):
            y = 3 + index * 4
            write(y, 0, f"{unit['label'][:15]:<15}", styles["title"])
            write(y, 16, unit["status"].replace("_", " "), styles[tone(unit["status"])])
            write(y, 31, f"{unit['target'] or 'USB only'}  ·  {unit['id']}", styles["muted"])
            if width >= 100:
                write(y, 59, unit["serial"], styles["muted"])
            for number, name in enumerate(("USB", "Relay", "Soak", "Manual", "Reset")):
                status = unit[f"phase{number}"]
                compact = {"RUNNING": "RUN", "PENDING": "—", "LEGACY": "Prior", "UNKNOWN": "?"}.get(status, status)
                name = name if width >= 65 else str(number)
                write(y+1, number * min(16, max(7, width//5)), f"{name} {compact}", styles[tone(status)])
            warning = f"{len(unit['warnings'])} warn · " if unit["warnings"] else ""
            write(y+2, 0, f"{warning}{unit['detail']}", styles["fail"] if tone(unit['status']) == "fail" else 0)
            cells = ["·"] * max(1, min(width-(78 if width >= 100 else 59), 72))
            for event in unit["timeline"]:
                start = max(0, int((event["start"] - controller.batch.data["epoch"]) / span * len(cells)))
                end = min(len(cells), max(start+1, int(((event["end"] or time.time()) -
                          controller.batch.data["epoch"]) / span * len(cells))))
                for position in range(start, end):
                    cells[position] = str(event["phase"])
            write(y, 77 if width >= 100 else 58, "".join(cells), styles["accent"])
        guidance = controller.guidance(units)
        message = "\n".join(line for line in dict.fromkeys([controller.message, guidance]) if line)
        lines = wrapped(message, width-2)
        for index, line in enumerate(lines[:4]):
            write(height-7+index, 0, line, styles["fail" if message.startswith("Action needed:") else "instruction"])
        if len(lines) > 4:
            write(height-4, 0, "Type details to read the full message.")
        if controller.panel:
            panel = wrapped(controller.panel, width-2)
            page = max(1, height-7)
            panel_offset = max(0, min(panel_offset, len(panel)-page))
            for y in range(3, height-3):
                write(y, 0, " " * max(0, width-1))
            for index, line in enumerate(panel[panel_offset:panel_offset+page]):
                colour = ("fail" if "FAIL" in line or line.startswith(("Command:", "Factory Reset")) else
                          "pass" if "PASS" in line else "instruction" if line.startswith(("Next:", "confirm-reset")) else None)
                write(index+3, 0, line, styles[colour] if colour else 0)
            write(height-4, 0, f"Details {panel_offset+1}–{min(len(panel), panel_offset+page)}/{len(panel)} · PgUp/PgDn scroll · Esc closes")
        write(height-3, 0, "add [IP] · connect · verify · relay PCB · swap · manual PCB [pass] · finish · reset", styles["title"])
        write(height-2, 0, "details [PCB]  ·  attempts  ·  help  ·  quit  |  ↑↓ history  PgUp/PgDn scroll  Esc back", styles["muted"])
        prompt_start = max(0, editor.cursor - max(1, width-4))
        write(height-1, 0, "> " + editor.text[prompt_start:])
        try:
            screen.move(height-1, min(editor.cursor-prompt_start+2, width-2))
            key = screen.get_wch()
        except curses.error:
            continue
        if key in ("\n", "\r"):
            command = editor.submit()
            if command.startswith("confirm-reset ") and editor.history and editor.history[-1] == command:
                editor.history.pop()
                editor.index = len(editor.history)
            controller.batch.data["command_history"] = editor.history
            controller.batch.save()
            panel_offset = 0
            try:
                controller.command(command, interactive)
            except Exception as exc:
                controller.report_error(command, exc)
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            editor.backspace()
        elif key == curses.KEY_UP:
            editor.recall(-1)
        elif key == curses.KEY_DOWN:
            editor.recall(1)
        elif key == curses.KEY_LEFT:
            editor.cursor = max(0, editor.cursor-1)
        elif key == curses.KEY_RIGHT:
            editor.cursor = min(len(editor.text), editor.cursor+1)
        elif key in (curses.KEY_HOME, "\x01"):
            editor.cursor = 0
        elif key in (curses.KEY_END, "\x05"):
            editor.cursor = len(editor.text)
        elif key == curses.KEY_DC:
            editor.delete()
        elif key == "\x15":
            editor.text, editor.cursor = "", 0
        elif key == "\x1b":
            controller.panel = None
            controller.reset_prompt = None
        elif key == curses.KEY_NPAGE:
            if controller.panel:
                panel_offset += max(1, height-7)
            else:
                offset += visible
        elif key == curses.KEY_PPAGE:
            if controller.panel:
                panel_offset = max(0, panel_offset-max(1, height-7))
            else:
                offset = max(0, offset-visible)
        elif isinstance(key, str) and key.isprintable():
            editor.insert(key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="JSON overrides; standard wiring is the default")
    parser.add_argument("--operator", default=os.getenv("USER", "operator"))
    parser.add_argument("--results", type=Path, default=ROOT / "QC_RESULTS")
    parser.add_argument("--resume", type=Path, help="Existing batch directory")
    parser.add_argument("--new", action="store_true", help="Start a fresh batch without the session picker")
    parser.add_argument("--plan", action="store_true", help="Print workflow/wiring; no hardware access")
    parser.add_argument("--check", action="store_true", help="Offline dependency/configuration check")
    args = parser.parse_args(argv)
    config = configuration(args.config)
    if args.plan:
        print("Phase 0 (independent of XR18): add [IP] -> USB copy/eject -> connect -> install/reboot -> verify + stage Manual -> WAIT_RIG.")
        print("Phase 1: wire the free XR18 -> relay PCB -> Houston backup -> MIDI -> 12-state calibration -> 647 states -> restore.")
        print("swap ID: physically remove rig cables, KEEP power/LAN; start matching-duration CPU soak.")
        print("Phase 2: four cores, local 80 C cutoff, <60 C preferred, 30-second host lease.")
        print("Phase 3: manual PCB pass signs off all four checks and >=10 full power cycles, or use manual PCB for details.")
        print("Phase 4: finish -> reset PCB -> confirm by code -> verify reset receipt before shipping.")
        print("Rig capture input order (L1..L5, Out1, Out2):", config["capture_inputs"])
        print("Aux1 -> Input1; Aux2..6 -> L1..L5 RETURNS. MIDI OUT -> opposite MIDI IN.")
        print("Input2/other input selectors require physical rewire/manual verification.")
        print(f"Power cycles: at least 10, with >= {config['power_off_seconds']} seconds power off each time.")
        print(HELP)
        return 0
    if args.check:
        missing = [name for name in ("numpy", "mido", "rtmidi") if importlib.util.find_spec(name) is None]
        commands = ["ssh", "jack_lsp", "lsblk", "sync", "rauc"]
        if not shutil.which("udisksctl"):
            commands += ["sudo", "mount", "umount"]
        if config["mixer_wifi"]:
            commands += ["iwctl", "ip"]
        missing += [name for name in commands if not shutil.which(name)]
        try:
            files = manual_fixture.read_archive(manual_fixture.ARCHIVE)
            print(f"Manual song and pedalboard: {len(files)} files, SHA-256 verified.")
        except (OSError, ValueError) as exc:
            missing.append(str(exc))
        if "rauc" not in missing:
            try:
                bundle = usb.bundle_info()
                print(f"USB bundle: {bundle['name']} ({bundle['bytes']/2**30:.2f} GiB). Signature checked by RAUC on install.")
            except Exception as exc:
                missing.append(explain(exc))
        print("Offline checks only: no SSH, JACK client, audio, Wi-Fi change, or CPU load.")
        print("Missing: " + ", ".join(missing) if missing else "Dependencies and configuration look ready.")
        print("Live device/mixer/thermal commissioning has NOT been performed by this check.")
        return int(bool(missing))
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Use a terminal for interactive QC; --plan and --check work without one.")
    if args.resume and (args.config or args.new):
        parser.error("Resume uses the saved configuration; do not supply --config or --new.")
    lock_path = Path(f"/tmp/artemis-rolling-qc-{os.getuid()}.lock")
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another rolling QC controller owns the bench.")
        if not (args.resume or args.new or args.config):
            args.resume = curses.wrapper(choose_session, args.results)
            if args.resume is False:
                return 0
        directory = args.resume or args.results / (
            "qc-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6])
        batch = Batch(directory, config, resume=bool(args.resume))
        controller = Controller(batch, args.operator)
        try:
            curses.wrapper(dashboard, controller)
        except KeyboardInterrupt:
            print("\nStopping owned QC jobs and restoring; leave devices powered and connected.")
        finally:
            errors = controller.close()
            print("Batch saved:", batch.directory)
            for error in errors:
                print(error, file=sys.stderr)
        return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
