"""Device side of the one-time transition from pre-USB QC to the manual bench."""
from __future__ import annotations

import fcntl
import json
from pathlib import Path
import re
import shutil
import sys

if __name__ == "__main__":
    import device
    import manual_fixture
    import service
else:
    from rolling import device, manual_fixture, service


def check_previous(previous, serial):
    original = json.loads((previous / "state.json").read_text())
    soak = json.loads((previous / "thermal-summary.json").read_text())
    if (original.get("serial") != serial or original.get("run_id") != previous.name
            or original.get("restored") is not True or soak.get("serial") != serial
            or soak.get("status") != "PASS" or soak.get("load_verified") is not True):
        raise RuntimeError("The original PCB, restoration or soak record does not match.")


def run(directory, serial, action, manifest_hash):
    if (device.serial() != serial or directory.parent != device.OWNER.parent
            or not re.fullmatch(r"qc-[A-Za-z0-9_-]+-legacy-U\d+", directory.name)):
        raise RuntimeError("Wrong PCB or QC attempt directory.")
    previous = directory.with_name(directory.name.replace("-legacy-U", "-U"))
    check_previous(previous, serial)
    run_id = directory.name
    state_path = directory / "state.json"
    if device.OWNER.exists():
        device.require_owner(run_id)
        device.restore(directory, run_id)
        device.OWNER.unlink(missing_ok=True)
    update = device.api("/api/updates/status")["update"]
    if update.get("active") or update.get("rebootRequired"):
        if action != "check" or not (directory / "update-job.json").exists():
            raise RuntimeError("Another install is in progress. Check Launchpad and leave power connected.")
        # RAUC refuses GetSlotStatus while copying. Use the pre-install
        # snapshot only to resume this exact job, then verify the new boot.
        ticket = json.loads((directory / "update-job.json").read_text())
        if (ticket["serial"] != serial or not update.get("id") or ticket["job"] != update["id"]
                or ticket["bundle"]["manifest_hash"] != manifest_hash):
            raise RuntimeError("A different update is active. Check Launchpad and leave power connected.")
        return {"boot": ticket["before"], "resume": True}
    service.idle()
    boot = service.boot_status()
    storage = device.api("/api/usb-transfer")["usb"]
    root = device.ROOT.parent.parent / "user-files"
    if (storage.get("mode") != "local" or not storage.get("localMounted")
            or storage.get("mountPoint") != str(root) or not root.is_mount() or root.is_symlink()):
        raise RuntimeError("Eject USB, unplug the data cable and disable USB Transfer in Launchpad.")
    if boot["health"] != "good" or boot["slot"] != boot["primary"]:
        raise RuntimeError("Wait for Launchpad to mark the booted slot good and primary, then retry.")
    if (directory / "update-installed.json").exists() and boot["manifest_hash"] != manifest_hash:
        raise RuntimeError("The previous installation did not boot the expected release. Check for a rollback.")
    if action == "check":
        return {"boot": boot, "resume": False}
    if action != "prepare" or boot["manifest_hash"] != manifest_hash:
        raise RuntimeError("The approved bundle is not active. Manual setup refused.")
    manual_fixture.stage(directory)
    houston = device.houston_path()
    running = device.healthy()
    device.acquire(run_id, serial)
    try:
        device.stop_houston(houston)
        # Reject conflicting files before creating a recovery archive.
        writes = manual_fixture.plan(directory, device.ROOT)
        if not writes:
            device.start_houston()
            device.OWNER.unlink()
            return {"ready": True, "manual_fixture": manual_fixture.SHA256, "unchanged": True}
        backup = device.api("/api/storage/archive", {"name": "PRE-MANUAL-" + run_id})
        device.atomic(state_path, {"run_id": run_id, "serial": serial, "restored": True,
                                   "original_running": running, "inspection": {"houston": str(houston)},
                                   "backup": backup["archive"]["name"]})
        shutil.copyfile(previous / "thermal-summary.json", directory / "thermal-summary.json")
        ready = device.manual_ready(directory, run_id, serial, manual_fixture.SHA256)
        return {**ready, "backup": backup["archive"]["name"]}
    except Exception:
        if device.OWNER.exists():
            device.restore(directory, run_id)
            device.OWNER.unlink(missing_ok=True)
        if running and not device.healthy():
            device.start_houston()
        raise


if __name__ == "__main__":
    with (device.OWNER.parent / "operation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        print(json.dumps(run(Path(__file__).resolve().parent, *sys.argv[1:])))
