#!/usr/bin/env python3
"""Uploaded per-attempt device helper. Uses only the normal Launchpad handoff."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import traceback
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from . import manual_fixture
else:
    import manual_fixture

ROOT = Path("/data/artemis/houston/data")
OWNER = Path("/data/artemis/qc/owner.json")
SD_111_ARCHIVE_SHA256 = "b092f3319758f63d912c19c868454b49631ef0254244b7de7936a1e0990f3fcc"


def atomic(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def serial():
    value = Path("/proc/device-tree/serial-number").read_text().strip("\x00\n")
    if not re.fullmatch(r"[a-fA-F0-9]{8,32}", value):
        raise RuntimeError("Invalid device hardware serial.")
    return value


def healthy():
    try:
        with urlopen("http://127.0.0.1:8765/health", timeout=2) as response:
            return json.load(response).get("ok") is True
    except (OSError, ValueError):
        return False


def houston_path():
    for p in [Path.home() / "artemis-os/src/houston", Path.home() / "houston",
              Path("/home/artemis/artemis-os/src/houston"),
              Path("/home/dev/artemis-os/src/houston"), Path("/opt/artemis/src/houston")]:
        if (p / "bin/return_to_launchpad.sh").is_file():
            return p.resolve()
    raise RuntimeError("Cannot find installed Houston handoff script.")


def api(path, body=None):
    request = Request("http://127.0.0.1:8764" + path,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=600) as response:
            result = json.load(response)
    except HTTPError as exc:
        try:
            raw = exc.read().decode(errors="replace")
        finally:
            exc.close()
        try:
            message = json.loads(raw).get("message") or raw
        except (ValueError, AttributeError):
            message = raw
        raise RuntimeError(f"Launchpad {path} (HTTP {exc.code}): {message[:1800]}") from None
    if not result.get("ok"):
        raise RuntimeError(f"Launchpad operation failed: {result}")
    return result


def ensure_local_storage(directory):
    before = api("/api/usb-transfer")["usb"]
    atomic(directory / "usb-before.json", before)
    if before.get("mode") == "local" and before.get("localMounted"):
        return before
    if before.get("hostConnected") is not False:
        raise RuntimeError("USB file transfer is active or its host connection is uncertain. "
                           "Eject Artemis User Files on that computer and disconnect its USB data cable, "
                           "then retry this unit. Keep power and Ethernet connected.")
    if not before.get("installed"):
        raise RuntimeError("Local User Files storage is unavailable; repair the device's storage setup before QC.")
    # A disconnected export can be safely returned to local ownership using
    # Launchpad's supported helper; never unmount an attached host's drive.
    after = api("/api/usb-transfer/disable", {})["usb"]
    atomic(directory / "usb-local.json", after)
    if after.get("mode") != "local" or not after.get("localMounted"):
        raise RuntimeError("Launchpad could not mount User Files locally; inspect its USB transfer status.")
    return after


def stop_houston(houston):
    environment = dict(os.environ)
    if (houston.parent / "launchpad/start_launchpad.sh").is_file():
        environment["LAUNCHPAD_DIR"] = str(houston.parent / "launchpad")
    subprocess.run(["bash", str(houston / "bin/return_to_launchpad.sh")],
                   cwd=houston.parent.parent, env=environment, check=True, timeout=180,
                   stdout=sys.stderr, stderr=sys.stderr)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if not healthy():
            return
        time.sleep(.25)
    raise RuntimeError("Houston still running after Return to Launchpad; refusing archive operation.")


def start_houston():
    api("/api/apps/houston/launch", {})
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if healthy():
            return
        time.sleep(1)
    raise RuntimeError("Houston did not become healthy.")


def inspect():
    from thermal import temperature, temperature_path, cpu_counters, throttle_flags
    result = {"serial": serial(), "hostname": platform.node(), "readiness_errors": [],
              "houston_running": healthy(),
              "model": Path("/proc/device-tree/model").read_text().strip("\x00\n"),
              "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
    probes = {"temperature_c": lambda: temperature(temperature_path()),
              "cores": lambda: sorted(cpu_counters()), "throttled": throttle_flags,
              "data_free_bytes": lambda: shutil.disk_usage(ROOT).free}
    for name, probe in probes.items():
        try:
            result[name] = probe()
        except Exception as exc:
            result["readiness_errors"].append(f"{name}: {exc}")
    try:
        houston = houston_path()
        revision = subprocess.run(["git", "-C", str(houston), "rev-parse", "HEAD"],
                                  capture_output=True, text=True)
        versions = houston.parent.parent / "RELEASE_NOTES.md"
        result.update(houston=str(houston), houston_revision=revision.stdout.strip(),
                      versions=versions.read_text()[:180] if versions.exists() else "not available",
                      backend_sha256=hashlib.sha256((houston / "backend/rpc.py").read_bytes()).hexdigest())
    except Exception as exc:
        result["readiness_errors"].append(f"Houston installation: {exc}")
    return result


def require_owner(run_id):
    if not OWNER.exists() or json.loads(OWNER.read_text()).get("run_id") != run_id:
        raise RuntimeError("Device is not owned by this QC attempt; inspect/recover the recorded owner.")


def acquire(run_id, expected):
    OWNER.parent.mkdir(parents=True, exist_ok=True)
    try:
        with OWNER.open("x") as stream:
            json.dump({"run_id": run_id, "serial": expected, "created_epoch": time.time()}, stream)
    except FileExistsError:
        require_owner(run_id)


def prepare(directory, run_id, expected):
    state_path = directory / "state.json"
    if state_path.exists():
        raise RuntimeError("This attempt was already prepared; recover it, then create a new attempt.")
    information = inspect()
    if information["readiness_errors"]:
        raise RuntimeError("; ".join(information["readiness_errors"]))
    if information["data_free_bytes"] < 256 * 1024 * 1024:
        raise RuntimeError("Less than 256 MiB free on the data partition.")
    if len(information["cores"]) != 4 or information["throttled"] & 0xF:
        raise RuntimeError("Core count or current power/throttle status failed readiness.")
    if information["temperature_c"] >= 80:
        raise RuntimeError("Device already at/above 80 C.")
    acquire(run_id, expected)
    state = {"run_id": run_id, "serial": expected, "inspection": information,
             "original_running": information["houston_running"], "backup": None, "restored": False}
    atomic(state_path, state)
    houston = Path(information["houston"])
    stop_houston(houston)
    state["usb_local"] = ensure_local_storage(directory)
    atomic(state_path, state)
    backup = api("/api/storage/archive", {"name": "PRE-QC-" + run_id})
    state["backup"] = backup["archive"]["name"]
    atomic(state_path, state)  # Durable recovery pointer before ANY fixture writes.
    atomic(directory / "archive.json", backup)
    with tarfile.open(directory / "config-before.tar.gz", "w:gz") as archive:
        for name in ["objects", "state", "midi", "pedalboards", "presets", "real-pedals",
                     "relay-coverage-manifest.json"]:
            p = ROOT / name
            if p.exists():
                archive.add(p, arcname=name)
    sys.path.insert(0, str(houston))
    from models.objects.base.lib.real_pedal import RealPedal
    # These definitions are temporary; the full archive is restored after Phase 1.
    for i in range(1, 6):
        path = ROOT / "real-pedals" / f"l{i}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic(path, RealPedal(name=f"L{i}", path=str(path), loop_id=f"L{i}", slot_index=i-1).to_dict())
    spec = importlib.util.spec_from_file_location("qc_populate", directory / "populate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.populate(ROOT, dry_run=True)  # Refuses unmarked numbered preset collisions.
    count, changed = module.populate(ROOT)
    midi_path = ROOT / "objects/midi-in-state.json"
    midi = json.loads(midi_path.read_text()) if midi_path.exists() else {"payload": {}}
    midi.setdefault("payload", {}).update(mode="thru", channel=1)
    midi_path.parent.mkdir(parents=True, exist_ok=True)
    atomic(midi_path, midi)
    state.update(fixture_count=count, changed_files=changed, fixture_ready=True)
    atomic(state_path, state)
    start_houston()
    return state


def storage_operation(path, body):
    try:
        return api(path, body)
    except RuntimeError as exc:
        logs = ROOT / "logs"
        if (path not in {"/api/storage/restore", "/api/storage/factory-reset"}
                or f"[Errno 16] Device or resource busy: '{logs}' -> " not in str(exc)
                or not logs.is_mount() or logs.is_symlink() or healthy()):
            raise
        launchpad = houston_path().parent / "launchpad"
        installed = launchpad / "webkiosk/user_archive.py"
        if hashlib.sha256(installed.read_bytes()).hexdigest() != SD_111_ARCHIVE_SHA256:
            raise
        storage = api("/api/usb-transfer")["usb"]
        if storage.get("mode") != "local" or not storage.get("localMounted"):
            raise
        sys.path.insert(0, str(launchpad))
        import qc_user_archive as archive
        if (archive.houston_data_dir() != ROOT or archive.houston_root() != ROOT.parent
                or archive.user_files_root() != ROOT.parent.parent / "user-files"
                or storage.get("mountPoint") != str(archive.user_files_root())):
            raise
        if path == "/api/storage/restore":
            return archive.restore_archive(body["archive"])
        archive.reset_houston_data(full=True)
        archive.finish_factory_reset(ROOT.parent.parent / "config")
        return api("/api/system/power", {"action": "restart-kiosk"})


def restore(directory, run_id):
    if (directory / "thermal-start.json").exists() and not (directory / "thermal-summary.json").exists():
        (directory / "thermal.cancel").touch()
        deadline = time.monotonic() + 35
        while not (directory / "thermal-summary.json").exists():
            if stopped_thermal_result(directory):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Cannot confirm thermal workers stopped; leave unit isolated and recover again.")
            time.sleep(.5)
    state_path = directory / "state.json"
    if not state_path.exists():
        # No state means preparation never reached its first mutation.
        if OWNER.exists():
            require_owner(run_id)
            OWNER.unlink()
        return {"restored": True, "note": "No preparation state or data changes."}
    state = json.loads(state_path.read_text())
    if state["serial"] != serial():
        raise RuntimeError("Recovery serial mismatch.")
    if OWNER.exists() or not state.get("restored"):
        require_owner(run_id)
    if not state.get("restored"):
        if state.get("backup"):
            stop_houston(Path(state["inspection"]["houston"]))
            storage_operation("/api/storage/restore", {"archive": state["backup"]})
        state["restored"] = True
        atomic(state_path, state)
    if state["original_running"] and not healthy():
        start_houston()
    return state


def thermal_start(directory, run_id, expected, duration):
    require_owner(run_id)
    state = json.loads((directory / "state.json").read_text())
    if not state.get("restored"):
        raise RuntimeError("Restore original data before the thermal soak.")
    if any((directory / f).exists() for f in ["thermal-start.json", "thermal-summary.json", "thermal.jsonl"]):
        raise RuntimeError("A thermal attempt already exists; never restart it implicitly.")
    stop_houston(Path(state["inspection"]["houston"]))
    (directory / "thermal.lease").touch()
    result = {"pid": None, "serial": expected, "duration_s": duration, "status": "RUNNING",
              "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
    # A crash around fork leaves durable evidence; an uncertain launch requires recovery.
    atomic(directory / "thermal-start.json", result)
    with (directory / "thermal-console.log").open("a") as log:
        child = subprocess.Popen([sys.executable, str(directory / "thermal.py"),
                                 "--directory", str(directory), "--duration", str(duration),
                                 "--serial", expected], stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    result["pid"] = child.pid
    atomic(directory / "thermal-start.json", result)
    return result


def thermal_retry(directory, run_id, expected, duration):
    state = json.loads((directory / "state.json").read_text())
    current = inspect()
    if not state.get("restored") or state["serial"] != expected:
        raise RuntimeError("Restore this unit before retrying its soak.")
    for key in ("boot_id", "backend_sha256"):
        if current.get(key) != state["inspection"].get(key):
            raise RuntimeError("Device rebooted or software changed since Phase 1; run a complete new QC attempt.")
    summary_path = directory / "thermal-summary.json"
    marker = directory / "thermal-retry.json"
    if summary_path.exists():
        previous = json.loads(summary_path.read_text())
        if previous.get("status") != "FAIL" or previous.get("serial") != expected:
            raise RuntimeError("Only a completed failed soak can be retried.")
        acquire(run_id, expected)
        history = directory / "thermal-attempts"
        history.mkdir(exist_ok=True)
        index = max([int(p.name) for p in history.iterdir() if p.name.isdigit()] or [0]) + 1
        destination = history / f"{index:03d}"
        destination.mkdir()
        atomic(marker, {"archive": str(destination), "started": False})
        for name in ("thermal-summary.json", "thermal-progress.json", "thermal-start.json", "thermal.jsonl",
                     "thermal-console.log", "thermal.cancel", "thermal.lease"):
            source = directory / name
            if source.exists():
                source.replace(destination / name)
    elif marker.exists() and not (directory / "thermal-start.json").exists():
        require_owner(run_id)  # Resume a launch interrupted after retaining its old evidence.
    else:
        raise RuntimeError("No completed failed soak to retry, or a soak may still be running; recover first.")
    result = thermal_start(directory, run_id, expected, duration)
    retained = json.loads(marker.read_text())
    atomic(marker, {**retained, "started": True})
    return {**result, "previous_attempt": retained["archive"]}


def stopped_thermal_result(directory):
    """Confirm a dead monitor's entire process group is gone, without killing by PID."""
    start = json.loads((directory / "thermal-start.json").read_text())
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if boot == start.get("boot_id"):
        group = start.get("pid")
        if not group:
            raise RuntimeError("Interrupted thermal launch. Power-cycle this failed unit, then recover.")
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            except FileNotFoundError:
                continue
            # State, parent PID, process group. Ignore reaped-but-still-visible zombies.
            if fields[0] != "Z" and int(fields[2]) == group:
                return None
    result = {"status": "FAIL", "serial": start["serial"], "duration_s": start["duration_s"],
              "elapsed_s": 0, "max_temp_c": None, "load_verified": False,
              "reason": "Thermal monitor exited or device rebooted without a complete result; load is stopped."}
    with (directory / "thermal.jsonl").open("a") as log:
        log.write(json.dumps({"type": "summary", **result}) + "\n")
    atomic(directory / "thermal-summary.json", result)
    return result


def thermal_status(directory):
    summary = directory / "thermal-summary.json"
    if summary.exists():
        return json.loads(summary.read_text())
    if not (directory / "thermal-start.json").exists():
        raise RuntimeError("No soak was started.")
    stopped = stopped_thermal_result(directory)
    if stopped:
        return stopped
    (directory / "thermal.lease").touch()
    progress = directory / "thermal-progress.json"
    freshness = progress if progress.exists() else directory / "thermal-start.json"
    if time.time() - freshness.stat().st_mtime > 10:
        (directory / "thermal.cancel").touch()
        raise RuntimeError("Thermal monitor stopped updating; cancellation requested.")
    return json.loads((progress if progress.exists() else directory / "thermal-start.json").read_text())


def manual_ready(directory, run_id, expected, digest):
    require_owner(run_id)
    result = json.loads((directory / "thermal-summary.json").read_text())
    if result.get("status") != "PASS" or result.get("serial") != expected:
        raise RuntimeError("Thermal test did not pass on this PCB.")
    receipt = {"ready": True}
    if digest:
        state_path = directory / "state.json"
        state = json.loads(state_path.read_text())
        if (digest != manual_fixture.SHA256 or state["serial"] != expected or
                not state.get("restored") or not state.get("backup")):
            raise RuntimeError("Check the manual archive and PRE-QC recovery record before continuing.")
        if healthy():
            stop_houston(Path(state["inspection"]["houston"]))
        try:
            writes = manual_fixture.plan(directory, ROOT)
        except (OSError, ValueError) as exc:
            # A name collision or missing fixture should not invalidate a good
            # thermal run. No Houston files have been changed at this point.
            receipt["warning"] = f"Set up the manual checks by hand. {exc}"
        else:
            state["restored"] = False
            atomic(state_path, state)
            try:
                manual_fixture.apply(writes)
            except OSError as exc:
                restore(directory, run_id)
                receipt["warning"] = f"Manual archive write failed. Original library restored. Set up by hand. {exc}"
            else:
                state.update(restored=True, manual_fixture=digest)
                atomic(state_path, state)
                receipt["manual_fixture"] = digest
    if not healthy():
        start_houston()
    OWNER.unlink()
    return receipt


def dispatch(args):
    if args.action != "inspect" and (not args.serial or serial() != args.serial):
        raise RuntimeError("Serial mismatch: refusing to operate on a different PCB at this IP.")
    if args.action == "inspect":
        return inspect()
    if args.action == "stage-manual":
        if OWNER.exists() or (args.directory / "state.json").exists():
            raise RuntimeError("Only stage the manual archive before relay preparation on an idle PCB.")
        return manual_fixture.stage(args.directory)
    if args.action in SERVICE_ACTIONS:
        import service
        if args.action == "usb-enable":
            return service.enable_usb()
        if args.action == "update-start":
            return service.start_update(args.directory, json.loads(args.bundle))
        if args.action == "update-resume":
            return service.resume_update(args.directory, json.loads(args.bundle))
        if args.action in {"update-status", "update-reboot"}:
            return service.update_status(args.directory, reboot=args.action == "update-reboot")
        if args.action == "update-verify":
            return service.verify_update(args.directory, json.loads(args.bundle))
        if args.action == "reset-preflight":
            return service.reset_preflight(args.directory)
        if args.action == "factory-reset":
            return service.factory_reset(args.directory, args.token)
        if args.action == "queue-reset":
            if not re.fullmatch(r"[a-f0-9]{32}", args.token):
                raise ValueError("Missing reset challenge.")
            subprocess.Popen([sys.executable, str(args.directory / "device.py"), "factory-reset",
                              "--run-id", args.run_id, "--directory", str(args.directory),
                              "--serial", args.serial, "--token", args.token], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"queued": True}
    if args.action == "prepare":
        return prepare(args.directory, args.run_id, args.serial)
    if args.action == "restore":
        return restore(args.directory, args.run_id)
    if args.action == "thermal-start":
        return thermal_start(args.directory, args.run_id, args.serial, args.duration)
    if args.action == "thermal-retry":
        return thermal_retry(args.directory, args.run_id, args.serial, args.duration)
    if args.action == "thermal-status":
        if not (args.directory / "thermal-summary.json").exists():
            require_owner(args.run_id)
        return thermal_status(args.directory)
    if args.action == "thermal-cancel":
        if (args.directory / "thermal-summary.json").exists():
            return {"already_stopped": True}
        require_owner(args.run_id)
        (args.directory / "thermal.cancel").touch()
        return {"cancel_requested": True}
    if args.action == "manual-ready":
        return manual_ready(args.directory, args.run_id, args.serial, args.token)
    if OWNER.exists():
        require_owner(args.run_id)
        if (args.directory / "thermal-start.json").exists() and not (args.directory / "thermal-summary.json").exists():
            raise RuntimeError("Wait for the local thermal watchdog to stop before releasing.")
        OWNER.unlink()
    return {"released": True}


SERVICE_ACTIONS = ["usb-enable", "update-start", "update-status", "update-reboot", "update-verify", "update-resume",
                   "reset-preflight", "factory-reset", "queue-reset"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inspect", "stage-manual", "prepare", "restore", "release", "thermal-start",
                                          "thermal-status", "thermal-cancel", "thermal-retry", "manual-ready", *SERVICE_ACTIONS])
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--serial", default="")
    parser.add_argument("--duration", type=int, default=0)
    parser.add_argument("--bundle")
    parser.add_argument("--token", default="")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.run_id):
        parser.error("Invalid run ID.")
    if args.directory.resolve() != Path("/data/artemis/qc") / args.run_id:
        parser.error("Unexpected attempt directory.")
    # A timed-out SSH client must not race a still-finishing prepare/archive with restore.
    with (OWNER.parent / "operation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            print(json.dumps(dispatch(args)), flush=True)
        except Exception as exc:
            if args.directory.is_dir():
                with (args.directory / "device-errors.log").open("a") as log:
                    log.write(traceback.format_exc() + "\n")
            print(f"QC device: {str(exc) or type(exc).__name__}", file=sys.stderr, flush=True)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
