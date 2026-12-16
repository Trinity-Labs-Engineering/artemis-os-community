"""Update a pre-USB QC unit and install the Manual song alongside the live runner."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time

from rolling import manual_fixture, usb
from rolling.hardware import ROOT, Session, deploy, target
from rolling.model import atomic_json, now, pcb_label, relay_verdict


def select_batch(directories, label):
    matches = []
    for directory in directories:
        document = json.loads((directory / "batch.json").read_text())
        rows = [u for u in document["units"] if pcb_label(u["label"]) == pcb_label(label)]
        if rows:
            if len({u["serial"] for u in rows}) != 1:
                raise ValueError("PCB number has conflicting serials. Check the QC records.")
            matches.append((directory, rows[-1], document["config"]))
    if len(matches) != 1:
        raise ValueError("Specify one existing batch with --resume QC_RESULTS/<session> and its PCB number.")
    directory, unit, config = matches[0]
    if (unit.get("phase0") != "LEGACY" or unit["status"] not in {"MANUAL", "WAIT_MANUAL"}
            or not unit["cleanup_ok"] or unit["phase1"] != "PASS" or unit["phase2"] != "PASS"
            or unit["phase4"] != "PENDING" or not re.fullmatch(r"U\d+", unit["id"])
            or not re.fullmatch(r"[0-9a-f]{8,32}", unit["serial"])):
        raise ValueError("This command is only for pre-USB PCBs waiting for manual checks after relay and soak passes.")
    return directory, unit, config


def audit(folder, unit):
    def read(name):
        return json.loads((folder / name).read_text())
    for stage, count in (("calibration", 12), ("relay", 647)):
        paths = list((folder / stage).glob("tones_*/run.json"))
        if len(paths) != 1:
            raise ValueError(f"Missing or ambiguous {stage} evidence.")
        relay_verdict(json.loads(paths[0].read_text()), count)
    midi, thermal, restored = read("midi.json"), read("thermal-summary.json"), read("device-restored.json")
    if (not midi.get("passed") or not midi.get("complete") or not restored.get("restored")
            or restored["serial"] != unit["serial"] or thermal["serial"] != unit["serial"]
            or thermal["status"] != "PASS" or not thermal.get("load_verified")
            or not 0 < thermal["max_temp_c"] < 80 or thermal["duration_s"] != unit["phase1_seconds"]
            or thermal["elapsed_s"] < thermal["duration_s"]):
        raise ValueError("Incomplete MIDI, restoration or soak evidence. Review the original attempt.")


def matches(boot, bundle):
    return (boot["slot"] == boot["primary"] and boot["health"] == "good"
            and boot["version"] == bundle["version"] and boot["manifest_hash"] == bundle["manifest_hash"])


def transfer(session, bundle):
    destination = Path("/data/artemis/user-files/Updates") / bundle["name"]
    part = destination.with_name(".qc-recovery-" + destination.name + ".part")
    session.run("test", "!", "-L", destination)
    session.run("test", "!", "-L", part)
    exists = session.run("python3", "-c", "import os,sys; print(int(os.path.exists(sys.argv[1])))",
                         destination).strip()
    if exists == "1":
        # The device helper verifies size and SHA-256 before installing.
        print("Checking the existing bundle on the PCB.")
        return
    print("Transferring the approved bundle over SSH. Keep the unit powered and USB disconnected.", flush=True)
    shell = shlex.join(["ssh", *session.options, "-o", "BatchMode=yes"])
    subprocess.run(["rsync", "--partial", "--inplace", "--info=progress2", "--timeout=90",
                    "-e", shell, str(usb.BUNDLE), session.target + ":" + str(part)], check=True)
    session.run("sync", "-f", part)
    session.run("mv", "-n", part, destination)


def install(session, remote, serial, bundle, resume):
    if not resume:
        transfer(session, bundle)
    ticket = session.action("update-resume" if resume else "update-start", remote, serial, bundle=bundle)
    if not ticket.get("job") or ticket.get("serial") != serial:
        raise RuntimeError("Unknown install job. Inspect Launchpad before trying again.")
    deadline = time.monotonic() + 1800
    previous = None
    while time.monotonic() < deadline:
        status = session.action("update-status", remote, serial)
        if status != previous:
            percent = status.get("progress")
            print(f"RAUC {str(percent)+'%' if percent is not None else ''}  {status['message']}", flush=True)
            previous = status
        if status["state"] == "failed":
            raise RuntimeError("Install failed. Review Launchpad before retrying.")
        if status["state"] == "succeeded" and status["rebootRequired"] and not status["active"]:
            session.action("update-reboot", remote, serial)
            session.close()
            return
        time.sleep(4)
    raise TimeoutError("Monitor timed out. Leave power on and check Launchpad.")


def login(session, serial):
    session.connect()
    if session.run("cat", "/proc/device-tree/serial-number").strip("\x00\n") != serial:
        raise ValueError("Wrong PCB at this address. Verify the printed PCB number and IP.")


def prepare(directory, unit, session, output):
    serial, label = unit["serial"], unit["label"]
    remote = Path("/data/artemis/qc") / f"{directory.name}-legacy-{unit['id']}"
    if not re.fullmatch(r"qc-[A-Za-z0-9_-]+-legacy-U\d+", remote.name) or len(remote.name) > 80:
        raise ValueError("Invalid attempt directory.")
    manual_fixture.read_archive(manual_fixture.ARCHIVE)
    bundle = usb.bundle_info()
    with usb.BUNDLE.open("rb") as stream:
        bundle["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    login(session, serial)
    deploy(session, remote)
    helper = Path(__file__).with_name("legacy_device.py")
    session.upload(helper, remote / helper.name)

    def action(name):
        _, current, _ = select_batch([directory], label)
        if (current["id"], current["serial"]) != (unit["id"], serial):
            raise RuntimeError("The active attempt changed. Review the runner.")
        return json.loads(session.run("python3", remote / helper.name, serial, name, bundle["manifest_hash"]))

    info = action("check")
    report = dict(serial=serial, attempt=unit["id"], address=session.target, before=info["boot"],
                  started=now(), bundle=bundle, usb_transfer_tested=False)
    record = output / "manual-preparation.json"
    if record.exists():
        previous = json.loads(record.read_text())
        if previous.get("serial") != serial or previous.get("bundle") != bundle:
            raise ValueError("The previous manual preparation belongs to another PCB or software version.")
        report = {**previous, "address": session.target, "resumed": now()}
    if info["resume"] or not matches(info["boot"], bundle):
        report["transport"] = "SSH"
        atomic_json(record, report)
        install(session, remote, serial, bundle, info["resume"])
        print("Restarting. Complete any firmware prompts on Launchpad. SSH may ask for the pedal password again.")
        time.sleep(12)
        for _ in range(90):
            try:
                with socket.create_connection((session.target.split("@")[1], 22), timeout=2):
                    break
            except OSError:
                time.sleep(2)
        else:
            raise RuntimeError("Check the new address and enable SSH, then repeat this command with the current IP.")
        login(session, serial)
        for attempt in range(45):
            try:
                report["update"] = session.action("update-verify", remote, serial, bundle=bundle)
                break
            except RuntimeError:
                if attempt == 44:
                    raise
                time.sleep(3)
        info = action("check")
    if info["resume"] or not matches(info["boot"], bundle):
        raise RuntimeError("Approved version and boot health were not verified.")
    report.update(after=info["boot"], verified=now())
    session.upload(manual_fixture.ARCHIVE, remote / (manual_fixture.NAME + ".part"))
    report["manual"] = action("prepare")
    atomic_json(record, report)
    if not report["manual"].get("ready") or report["manual"].get("manual_fixture") != manual_fixture.SHA256:
        raise RuntimeError(report["manual"].get("warning", "Manual setup not confirmed. Check Houston."))
    print(f"{label} ready. Select Manual in Jam. In the original QC window use manual {label}.")


def main():
    parser = argparse.ArgumentParser(prog="./QC.sh --prepare-manual", description=__doc__)
    parser.add_argument("pcb")
    parser.add_argument("address", nargs="?", help="Current IP or last octet if it has changed")
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    dirs = [args.resume] if args.resume else [p.parent for p in (ROOT / "QC_RESULTS").glob("*/batch.json")]
    directory, unit, config = select_batch(dirs, args.pcb)
    folder = directory / unit["id"]
    audit(folder, unit)
    address = target(args.address or unit["target"], config)
    print(f"{unit['label']}  {unit['serial']}  {address}  ·  relay, MIDI and soak verified.")
    print("Keep the live QC window open. Wait until preparation finishes before signing off this PCB.")
    with (folder / ".manual-preparation.lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        session = Session(address, Path(tmp) / "ssh")
        try:
            prepare(directory, unit, session, folder)
        finally:
            if session.alive():
                session.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError, KeyError) as exc:
        sys.exit(f"Manual preparation stopped. {exc}\nKeep power on during installation. Check Launchpad, then repeat the same command.")
