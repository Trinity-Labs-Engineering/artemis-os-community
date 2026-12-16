"""Persistent workflow and verdicts, independent of hardware and the terminal."""
from __future__ import annotations

from datetime import datetime, timezone
import csv
import html
import json
import math
from pathlib import Path
import re
import threading
import time

MANUAL_CHECKS = {
    "guitar": "Guitar: both inputs, both buses/output selections, both outputs",
    "fixed_loops": "Fixed loops 6 and 7: real pedals, engaged and bypassed",
    "switches": "Every footswitch: repeated presses, holds and releases",
    "leds": "Every LED: all supported colours and brightness",
}
ACTIVE = {"USB_COPY", "WAIT_CONNECT", "INSTALL", "WAIT_BOOT", "WAIT_RIG", "PHASE1", "WAIT_SWAP", "SOAK",
          "WAIT_MANUAL", "MANUAL", "WAIT_RESET", "RESETTING", "WAIT_RECEIPT", "RESET_CHECK", "INTERRUPTED"}
RESERVED_IP = ACTIVE - {"WAIT_MANUAL", "MANUAL", "WAIT_RESET"}


def pcb_label(value):
    match = re.fullmatch(r"(?:pcb[-_ ]?)?(\d{1,9})", value.strip(), re.I)
    return f"PCB-{int(match[1]):03d}" if match else value.strip()


def session_name(directory):
    path = directory / "session.json"
    return json.loads(path.read_text())["name"] if path.exists() else directory.name


def rename_session(directory, name):
    if not name.strip() or not name.isprintable() or len(name) > 64:
        raise ValueError("Enter a session name of 1–64 printable characters.")
    atomic_json(directory / "session.json", {"name": name.strip()})


def now():
    return datetime.now(timezone.utc).isoformat()


def cycle_summary(unit):
    if signoff := unit.get("manual_attestation"):
        return (f"Operator confirmed ≥{signoff['minimum_cycles']} power cycles, "
                f"each ≥{signoff['minimum_off_seconds']} s off ({signoff['operator']}).")
    return (f"Power cycles: {unit['power_cycles']}/10, shortest off-time: "
            f"{unit.get('minimum_power_off_seconds', 'not recorded')} seconds")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def relay_verdict(document, expected_count=647):
    """Never accept exit status alone, a subset, or a stitched-together retest."""
    rows = document.get("entries", [])
    if not document.get("complete") or document.get("error") or document.get("restoration_error"):
        raise ValueError("Relay run incomplete, errored, or failed to restore bypass.")
    if len(rows) != expected_count or len({r["preset"] for r in rows}) != expected_count:
        raise ValueError("Missing or duplicate relay measurements.")
    if expected_count == 647:
        if not document.get("exhaustive") or {r["preset"] for r in rows} != set(range(647)):
            raise ValueError("Not an exhaustive 647-state run.")
        if len({r["state_code"] for r in rows}) != 647:
            raise ValueError("Duplicate relay topologies.")
        if sum(sum(c != "0" for c in r["state_code"]) == 5 for r in rows) != 240:
            raise ValueError("Missing all-five-loop arrangements.")
    if any(not r.get("passed") or r.get("errors") or r.get("measurement", {}).get("xruns", -1) != 0
           for r in rows):
        raise ValueError("A relay measurement failed; inspect run.json and saved failure audio.")
    baseline = next((r for r in rows if r.get("state_code") == "00000000"), {})
    restored = document.get("restored_route", {})
    applied = baseline.get("route", {}).get("applied")
    if (not applied or restored.get("status") != "known" or restored.get("lastError") or
            restored.get("applied") != applied):
        raise ValueError("Relay bypass restoration was not verified against the measured baseline.")
    xruns = document.get("jack_xruns_total")
    if not isinstance(xruns, int) or xruns < 0:
        raise ValueError("Missing host xrun accounting.")
    return [f"{xruns} host JACK xruns outside captures; this was not a zero-xrun run."] if xruns else []


class Batch:
    def __init__(self, directory, config=None, resume=False):
        self.directory = Path(directory).resolve()
        self.lock = threading.RLock()
        self.directory.mkdir(parents=True, exist_ok=True)
        if resume:
            self.data = json.loads((self.directory / "batch.json").read_text())
            if self.data.get("schema") != 1:
                raise ValueError("Unsupported QC batch schema.")
            for unit in self.data["units"]:
                label = pcb_label(unit["label"])
                if label != unit["label"]:
                    unit["original_label"] = unit["label"]
                    unit["label"] = label
                unit.setdefault("phase0", "LEGACY")
                unit.setdefault("phase4", "PENDING")
                if (self.data["rig_unit"] == unit["id"] and unit["phase1"] == "PENDING"
                        and unit["phase0"] in {"RUNNING", "FAIL", "PASS"}):
                    self.data["rig_unit"] = None
                if unit["status"] == "PASS" and unit["phase4"] != "PASS":
                    unit.update(status="WAIT_RESET", detail="Previous checklist passed; factory reset outstanding.")
                if unit["status"] == "RESETTING":
                    self.reset_result(unit["id"], None, "Reset interrupted. Verify locally before proceeding.", save=False)
                if unit["status"] == "USB_COPY":
                    self.end_event(unit, 0)
                    unit.update(status="FAIL", phase0="FAIL", cleanup_ok=True,
                                detail="USB copy interrupted. Inspect/eject the volume before retrying.")
                if unit["status"] == "INSTALL":
                    unit.update(status="WAIT_BOOT", detail="Check Launchpad update status. Never interrupt installation.")
                if unit["status"] in {"PHASE1", "SOAK"}:
                    unit["phase2" if unit["status"] == "SOAK" else "phase1"] = "FAIL"
                    unit["status"] = "INTERRUPTED"
                    unit["detail"] = "Previous controller stopped. Use recover; never assumed passed."
                    unit["cleanup_ok"] = False
                    for event in unit["timeline"]:
                        if event["end"] is None:
                            event["end"] = time.time()
        else:
            self.data = {"schema": 1, "started": now(), "epoch": time.time(),
                         "config": config or {}, "rig_unit": None, "units": []}
        self.save()

    def unit(self, identifier):
        for unit in self.data["units"]:
            if unit["id"] == identifier.upper():
                return unit
        matches = [unit for unit in self.data["units"] if unit["label"].casefold() == pcb_label(identifier).casefold()]
        if len({unit['serial'] for unit in matches}) > 1:
            raise ValueError("Ambiguous PCB label. Use the exact U-number from attempts.")
        if matches:
            return matches[-1]
        raise ValueError(f"Unknown unit {identifier!r}. Use PCB-006, 6 or an exact U-number such as U014.")

    def next_label(self):
        numbers = [int(unit["label"][4:]) for unit in self.data["units"]
                   if re.fullmatch(r"PCB-\d+", unit["label"])]
        return f"PCB-{max(numbers, default=0)+1:03d}"

    def usb_owner(self):
        return next((unit for unit in self.data["units"] if unit["status"] == "USB_COPY"), None)

    def require_usb_free(self):
        owner = self.usb_owner()
        if owner:
            raise ValueError(f"{owner['label']} is copying over USB. Wait for ejection before changing drives.")

    def require_rig_free(self):
        if self.data["rig_unit"]:
            owner = self.unit(self.data["rig_unit"])
            raise ValueError(f"{owner['label']} owns the audio/MIDI rig. Wait for cleanup and swap {owner['label']} "
                             "before starting another relay test. USB updates can continue.")

    def add(self, target, label, serial, retry_of=None, metadata=None, *, usb=False):
        with self.lock:
            if usb:
                self.require_usb_free()
            else:
                self.require_rig_free()
            retry = self.unit(retry_of) if retry_of else None
            label = retry["label"] if retry else pcb_label(label) or self.next_label()
            if re.fullmatch(r"U\d+", label, re.I) or not label.isprintable():
                raise ValueError("Choose a PCB label, not an attempt number.")
            if retry and (retry["serial"] != serial or retry["status"] != "FAIL" or not retry["cleanup_ok"]):
                raise ValueError("Retry requires a cleaned-up failed attempt for this serial.")
            for u in self.data["units"]:
                if u["label"].casefold() == label.casefold() and u["serial"] != serial:
                    raise ValueError(f"{label} already belongs to a different hardware serial.")
                if target and u["target"] == target and u["status"] in RESERVED_IP:
                    raise ValueError("That IP is already assigned to an active unit.")
                if u["serial"] == serial and (u["status"] in ACTIVE or not retry or u["status"] == "PASS"):
                    raise ValueError("Serial already recorded. Use retry on a failed attempt.")
            identifier = f"U{len(self.data['units']) + 1:03d}"
            unit = {"id": identifier, "target": target, "label": label, "serial": serial,
                    "phase0": "LEGACY", "phase4": "PENDING",
                    "status": "PHASE1", "detail": "Preparing", "created": now(),
                    "phase1": "RUNNING", "phase2": "PENDING", "phase3": "PENDING",
                    "phase1_seconds": None, "cleanup_ok": False, "warnings": [],
                    "manual": {}, "power_cycles": 0, "notes": [], "retry_of": retry_of,
                    "timeline": [{"phase": 1, "start": time.time(), "end": None}]}
            unit.update(metadata or {})
            if usb:
                unit.update(status="USB_COPY", phase0="RUNNING", phase1="PENDING", detail="Starting USB transfer",
                            timeline=[{"phase": 0, "start": time.time(), "end": None}])
            self.data["units"].append(unit)
            if not usb:
                self.data["rig_unit"] = identifier
            self.save()
            return unit

    def update_verified(self, identifier, evidence, fixture=None):
        with self.lock:
            unit = self.unit(identifier)
            recovering = self.can_verify_failed_update(unit) and evidence.get("recovered_from_rauc") is True
            if (not (recovering or (unit["status"] == "WAIT_BOOT" and unit["phase0"] == "RUNNING"))
                    or evidence.get("serial") != unit["serial"] or evidence.get("verified") is not True):
                raise ValueError("A verified USB update on this PCB is required before Phase 1.")
            if recovering:
                unit["update_recovery"] = {"at": now(), "previous_detail": unit["detail"], "previous_phase0": "FAIL"}
                unit["notes"].append({"at": now(), "operator": "QC runner",
                                      "text": "Recovered interrupted update monitoring using the USB readback, "
                                              "install job and RAUC activation on the new boot."})
            self.end_event(unit, 0)
            unit.update(status="WAIT_RIG", phase0="PASS", update_evidence=evidence, manual_fixture=fixture,
                        detail=f"Update verified. When wired to the free rig, type relay {unit['label']}.")
            self.save()

    def can_verify_failed_update(self, unit):
        return (unit["status"] == "FAIL" and unit["phase0"] == "FAIL" and unit["cleanup_ok"]
                and unit["phase1"] == "PENDING" and unit.get("bundle") is not None
                and self.unit(unit["label"])["id"] == unit["id"]
                and (self.directory / unit["id"] / "update-job.json").is_file())

    def start_relay(self, identifier, inspection):
        with self.lock:
            self.require_rig_free()
            unit = self.unit(identifier)
            evidence = unit.get("update_evidence", {})
            if (unit["status"] != "WAIT_RIG" or unit["phase0"] != "PASS" or unit["phase1"] != "PENDING"
                    or evidence.get("verified") is not True or evidence.get("serial") != unit["serial"]
                    or inspection.get("serial") != unit["serial"]):
                raise ValueError("Verify the USB update on the same PCB before starting relays.")
            self.data["rig_unit"] = unit["id"]
            unit["timeline"].append({"phase": 1, "start": time.time(), "end": None})
            unit.update(status="PHASE1", phase1="RUNNING", inspection=inspection,
                        detail="Starting relay and MIDI checks.")
            self.save()

    def phase1_done(self, identifier, passed, seconds, detail, cleanup_ok, warnings=()):
        with self.lock:
            u = self.unit(identifier)
            u.update(phase1="PASS" if passed and cleanup_ok else "FAIL",
                     phase1_seconds=max(1, math.ceil(seconds)), cleanup_ok=cleanup_ok,
                     status="WAIT_SWAP" if passed and cleanup_ok else "FAIL", detail=detail)
            u["warnings"].extend(warnings)
            self.end_event(u, 1)
            self.save()

    def swap(self, identifier):
        with self.lock:
            u = self.unit(identifier)
            if self.data["rig_unit"] != identifier or not u["cleanup_ok"]:
                raise ValueError("This unit does not own the rig, or restoration needs recovery.")
            if u["status"] not in {"WAIT_SWAP", "FAIL"}:
                raise ValueError("Wait for Phase 1 to finish.")
            self.data["rig_unit"] = None
            start_soak = u["status"] == "WAIT_SWAP"
            if start_soak:
                u.update(status="SOAK", phase2="RUNNING", detail="Starting temperature soak")
                u["timeline"].append({"phase": 2, "start": time.time(), "end": None})
            self.save()
            return start_soak

    def soak_done(self, identifier, result):
        with self.lock:
            u = self.unit(identifier)
            peak = result.get("max_temp_c")
            valid = (result.get("status") == "PASS" and result.get("serial") == u["serial"]
                     and result.get("duration_s") == u["phase1_seconds"]
                     and result.get("elapsed_s", 0) >= u["phase1_seconds"]
                     and isinstance(peak, (int, float)) and math.isfinite(peak) and 0 < peak < 80
                     and result.get("load_verified") is True and u["cleanup_ok"])
            u.update(status="WAIT_MANUAL" if valid else "FAIL",
                     phase2="PASS" if valid else "FAIL", thermal=result,
                     detail=result.get("reason", "Invalid or incomplete thermal evidence"))
            u["warnings"].extend(result.get("warnings", []))
            self.end_event(u, 2)
            self.save()

    def retry_soak(self, identifier, archive):
        with self.lock:
            u = self.unit(identifier)
            if (u["status"] != "FAIL" or u["phase1"] != "PASS" or u["phase2"] != "FAIL"
                    or not u["cleanup_ok"] or u["phase3"] != "PENDING"):
                raise ValueError("Soak retry requires a passed Phase 1, failed/stopped Phase 2 and confirmed cleanup.")
            if any(v["id"] != identifier and v["serial"] == u["serial"] and v["status"] in ACTIVE
                   for v in self.data["units"]):
                raise ValueError("Another attempt for this serial is active.")
            u.setdefault("thermal_history", []).append({"result": u.get("thermal"), "archive": str(archive), "at": now()})
            u.pop("thermal_progress", None)
            u.update(status="SOAK", phase2="RUNNING", detail="Retrying the full soak; previous failure retained")
            u["timeline"].append({"phase": 2, "start": time.time(), "end": None})
            self.save()

    def manual_start(self, identifier):
        with self.lock:
            u = self.unit(identifier)
            if u["status"] != "WAIT_MANUAL":
                raise ValueError("Both automated phases must pass before manual checks.")
            u.update(status="MANUAL", phase3="RUNNING", detail="Manual checks in progress")
            u["timeline"].append({"phase": 3, "start": time.time(), "end": None})
            self.save()

    def manual_pass(self, identifier, operator):
        """Record a single operator declaration, without inventing stopwatch readings."""
        with self.lock:
            u = self.unit(identifier)
            if (u["status"] not in {"WAIT_MANUAL", "MANUAL"} or not u["cleanup_ok"]
                    or u["phase0"] not in {"PASS", "LEGACY"} or u["phase1"] != "PASS" or u["phase2"] != "PASS"):
                raise ValueError("Manual sign-off requires passed relay/MIDI and soak tests with confirmed cleanup.")
            if any(not row["passed"] for row in u["manual"].values()):
                raise ValueError("A check failed. Retest and explicitly mark that check before signing off.")
            stamp = now()
            if u["status"] == "WAIT_MANUAL":
                u["timeline"].append({"phase": 3, "start": time.time(), "end": None})
            u["manual_attestation"] = {"operator": operator, "at": stamp, "checks": list(MANUAL_CHECKS),
                                       "minimum_cycles": 10, "minimum_off_seconds": self.data["config"]["power_off_seconds"]}
            for check in MANUAL_CHECKS:
                if check not in u["manual"]:
                    row = {"passed": True, "operator": operator, "at": stamp, "note": "Operator sign-off (manual pass)"}
                    u["manual"][check] = row
                    u.setdefault("manual_history", []).append({"check": check, **row})
            u.update(status="WAIT_RESET", phase3="PASS", detail="Manual checks signed off. Factory reset required.")
            self.end_event(u, 3)
            self.save()

    def mark(self, identifier, check, result, note, operator):
        with self.lock:
            u = self.unit(identifier)
            if u["status"] != "MANUAL" or check not in MANUAL_CHECKS or result not in {"pass", "fail"}:
                raise ValueError("Use mark ID guitar|fixed_loops|switches|leds pass|fail [note] during Phase 3.")
            u["manual"][check] = {"passed": result == "pass", "note": note,
                                  "operator": operator, "at": now()}
            u.setdefault("manual_history", []).append({"check": check, **u["manual"][check]})
            self.save()

    def note(self, identifier, text, operator):
        with self.lock:
            self.unit(identifier)["notes"].append({"text": text, "operator": operator, "at": now()})
            self.save()

    def manual_fail(self, identifier, reason, operator):
        with self.lock:
            u = self.unit(identifier)
            if u["status"] not in {"WAIT_MANUAL", "MANUAL"}:
                raise ValueError("Use fail only for a unit awaiting/in manual checks; cancel an active test.")
            u.update(status="FAIL", phase3="FAIL", detail="Manual QC failed: " + reason)
            u["notes"].append({"text": reason, "operator": operator, "at": now()})
            self.end_event(u, 3)
            self.save()

    def cycles(self, identifier, count, off_seconds, operator):
        with self.lock:
            u = self.unit(identifier)
            if u["status"] != "MANUAL" or not 0 <= count <= 1000:
                raise ValueError("Record the actual completed power cycles during Phase 3.")
            minimum = self.data["config"]["power_off_seconds"]
            if not math.isfinite(off_seconds) or off_seconds < minimum:
                raise ValueError(f"Each cycle requires at least {minimum} seconds disconnected from power.")
            u.update(power_cycles=count, cycles_operator=operator, cycles_recorded_at=now())
            u["minimum_power_off_seconds"] = off_seconds
            self.save()

    def finish(self, identifier):
        with self.lock:
            u = self.unit(identifier)
            if (u["status"] != "MANUAL" or u["phase1"] != "PASS" or u["phase2"] != "PASS"
                    or not u["cleanup_ok"] or set(u["manual"]) != set(MANUAL_CHECKS) or u["power_cycles"] < 10):
                raise ValueError("Record all four manual checks and at least ten complete power cycles.")
            if u.get("minimum_power_off_seconds", 0) < self.data["config"]["power_off_seconds"]:
                raise ValueError("Minimum power-off interval has not been recorded.")
            passed = all(row["passed"] for row in u["manual"].values())
            u.update(phase3="PASS" if passed else "FAIL", status="WAIT_RESET" if passed else "FAIL",
                     detail="Manual checks passed. Factory reset required." if passed else "Manual QC failed")
            self.end_event(u, 3)
            self.save()

    def begin_reset(self, identifier, operator):
        with self.lock:
            unit = self.unit(identifier)
            if (unit["status"] not in {"WAIT_RESET", "RESET_CHECK"} or not unit["cleanup_ok"]
                    or any(unit[f"phase{phase}"] != "PASS" for phase in (1, 2, 3))
                    or unit["phase0"] not in {"PASS", "LEGACY"}):
                raise ValueError("Finish and pass manual QC before factory reset.")
            unit["timeline"].append({"phase": 4, "start": time.time(), "end": None})
            unit.update(status="RESETTING", phase4="RUNNING", reset_operator=operator, detail="Factory reset in progress")
            self.save()

    def reset_result(self, identifier, evidence, detail, save=True):
        with self.lock:
            unit = self.unit(identifier)
            if unit["status"] not in {"RESETTING", "WAIT_RECEIPT", "RESET_CHECK"}:
                raise ValueError("No factory reset in progress.")
            passed = bool(evidence and evidence.get("serial") == unit["serial"] and unit.get("reset_token")
                          and evidence.get("token") == unit["reset_token"] and all(
                evidence.get(key) is True for key in ("factory_reset", "base_locked", "ssh_disabled", "credentials_cleared",
                                                      "wifi_cleared", "qc_cleared", "browser_cleared", "storage_cleared")))
            unit.update(status="PASS" if passed else "RESET_CHECK", phase4="PASS" if passed else "UNKNOWN",
                        reset_evidence=evidence, detail=detail if not passed else "Factory reset verified. QC complete.")
            self.end_event(unit, 4)
            if save:
                self.save()

    @staticmethod
    def end_event(unit, phase):
        for event in unit["timeline"]:
            if event["phase"] == phase and event["end"] is None:
                event["end"] = time.time()

    def update(self, identifier, **fields):
        with self.lock:
            self.unit(identifier).update(fields)
            if set(fields) <= {"detail", "thermal_progress"}:
                if time.monotonic() - getattr(self, "_last_progress_save", 0) < 5:
                    return
                self._last_progress_save = time.monotonic()
            self.save()

    def save(self):
        with self.lock:
            atomic_json(self.directory / "batch.json", self.data)
            for u in self.data["units"]:
                folder = self.directory / u["id"]
                atomic_json(folder / "QC.json", u)
                lines = [f"Artemis QC: {u['status']}", f"Unit: {u['id']} — {u['label']}",
                         f"Serial: {u['serial']}", f"Address: {u['target']}",
                         " | ".join(f"Phase {number}: {u[f'phase{number}']}" for number in range(5)),
                         u["detail"], cycle_summary(u),
                         f"Required power-off wait: {self.data['config']['power_off_seconds']} s",
                         "SHIP ELIGIBLE" if u["status"] == "PASS" and u["phase4"] == "PASS" else "DO NOT SHIP — failed or incomplete",
                         "USB and reset evidence:", json.dumps([u.get("update_evidence"), u.get("reset_evidence")], indent=2),
                         "", *u["warnings"], "", "Manual evidence:", json.dumps(u["manual"], indent=2),
                         *([json.dumps(u["manual_attestation"], indent=2)] if u.get("manual_attestation") else []),
                         "", "Operator notes:", json.dumps(u["notes"], indent=2),
                         "", "Coverage: 647 steady-state loop topologies on Input 1; not every transition,",
                         "switching-latency qualification, or exhaustive input-selector combinations."]
                (folder / "QC.txt").write_text("\n".join(lines) + "\n")
            self.timeline()

    def timeline(self):
        with (self.directory / "timeline.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["unit", "serial", "phase", "start_epoch", "end_epoch", "status", "pcb"])
            for u in self.data["units"]:
                for e in u["timeline"]:
                    writer.writerow([u["id"], u["serial"], e["phase"], e["start"], e["end"], u["status"], u["label"]])
        epoch = self.data["epoch"]
        span = max(1, time.time() - epoch)
        rows = []
        colours = {0: "#7c52ac", 1: "#c96b25", 2: "#2869ab", 3: "#438449", 4: "#137877"}
        for u in self.data["units"]:
            bars = []
            for e in u["timeline"]:
                left = max(0, (e["start"] - epoch) / span * 100)
                width = max(.1, ((e["end"] or time.time()) - e["start"]) / span * 100)
                bars.append(f'<span title="Phase {e["phase"]}" style="left:{left:.3f}%;width:{width:.3f}%;'
                            f'background:{colours[e["phase"]]}">{e["phase"]}</span>')
            rows.append(f'<tr><td>{html.escape(u["label"] + " " + u["id"])}</td>'
                        f'<td>{html.escape(u["target"])}</td><td>{html.escape(u["status"])}</td>'
                        f'<td class="bar">{"".join(bars)}</td></tr>')
        (self.directory / "timeline.html").write_text(
            '<!doctype html><meta charset="utf-8"><title>Artemis QC Timeline</title>'
            '<style>body{font:16px sans-serif;background:#121212;color:white}table{width:100%}'
            'td{padding:8px}.bar{position:relative;width:60%;height:26px;background:#292929}'
            'span{position:absolute;top:4px;height:24px;text-align:center}</style>'
            '<h1>Artemis QC Timeline</h1><p>0: USB Update · 1: Relay/MIDI · 2: Heat Soak · 3: Manual · 4: Reset · '
            f'Left to right: 0–{span/60:.1f} minutes. Reload to update.</p><table>'
            + "".join(rows) + "</table>")
