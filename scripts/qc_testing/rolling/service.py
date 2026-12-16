"""Runs on the unit, under the existing per-device QC operation lock."""
from __future__ import annotations

import hashlib
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time

if __package__:
    from . import device
else:
    import device

ACCESS = Path("/data/system/ssh-access")


def command(*args):
    return subprocess.run(args, text=True, check=True, capture_output=True, timeout=30).stdout.strip()


def boot_status():
    payload = json.loads(command("sudo", "-n", "/usr/local/sbin/artemis-usb-transfer", "rauc-slot-status"))
    matches = [(name, slot) for row in payload["slots"] for name, slot in row.items()
               if slot.get("class") == "rootfs" and slot.get("state") == "booted"]
    if len(matches) != 1 or matches[0][0] not in {"rootfs.0", "rootfs.1"}:
        raise RuntimeError("Could not identify the running RAUC root filesystem.")
    name, slot = matches[0]
    status = slot.get("slot_status") or {}
    return {"boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(), "slot": name,
            "primary": payload.get("boot_primary"), "health": slot.get("boot_status"),
            "rauc_status": status.get("status"),
            "installed_at": (status.get("installed") or {}).get("timestamp"),
            "activated_at": (status.get("activated") or {}).get("timestamp"),
            "version": (status.get("bundle") or {}).get("version"),
            "manifest_hash": (status.get("bundle") or {}).get("hash")}


def idle():
    if device.OWNER.exists():
        raise RuntimeError("A QC attempt owns this PCB. Recover that attempt first.")
    update = device.api("/api/updates/status")["update"]
    firmware = update.get("firmware", {})
    if update.get("active") or update.get("rebootRequired") or firmware.get("active") or firmware.get("pendingAfterReboot"):
        raise RuntimeError("Wait for the current update and its restart to finish in Launchpad.")
    if firmware.get("required"):
        raise RuntimeError("Complete the required firmware update in Launchpad first.")


def enable_usb():
    idle()
    device.stop_houston(device.houston_path())
    current = device.api("/api/usb-transfer")["usb"]
    if current["mode"] != "usb":
        current = device.api("/api/usb-transfer/enable", {})["usb"]
    if current["mode"] != "usb" or current["localMounted"]:
        raise RuntimeError("Launchpad did not export the USB drive.")
    return current


def start_update(directory, bundle):
    idle()
    if not re.fullmatch(r"artemis_os_sd_V[0-9.]+\.raucb", bundle["name"]) or bundle["version"] + ".raucb" != bundle["name"]:
        raise ValueError("Unexpected SD bundle name or version.")
    before = boot_status()
    device.stop_houston(device.houston_path())
    storage = device.ensure_local_storage(directory)
    path = Path(storage["mountPoint"]) / "Updates" / bundle["name"]
    if path.is_symlink() or not path.is_file() or path.stat().st_size != bundle["bytes"]:
        raise RuntimeError("The expected USB bundle is missing or incomplete on the PCB.")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != bundle["sha256"]:
            raise RuntimeError("USB readback checksum mismatch. Inspect the cable and drive; do not install.")
    ticket = {"serial": device.serial(), "before": before, "bundle": bundle}
    device.atomic(directory / "usb-readback.json", ticket)
    update = device.api("/api/updates/install", {"path": path.name})["update"]
    if not update.get("id") or update.get("bundle") != path.name:
        raise RuntimeError("Unrecognised update job. Check Launchpad before continuing.")
    ticket["job"] = update["id"]
    device.atomic(directory / "update-job.json", ticket)
    return ticket


def update_status(directory, reboot=False):
    ticket = json.loads((directory / "update-job.json").read_text())
    update = device.api("/api/updates/status")["update"]
    if update.get("id") != ticket["job"] or update.get("bundle") != ticket["bundle"]["name"]:
        raise RuntimeError("Launchpad update job changed. Verify the installed boot before proceeding.")
    if reboot:
        if update["state"] != "succeeded" or not update["rebootRequired"] or update["active"]:
            raise RuntimeError("RAUC has not confirmed a successful install. Restart refused.")
        device.atomic(directory / "update-installed.json", ticket)
        device.api("/api/system/reboot", {})
    return {key: update.get(key) for key in ("state", "progress", "message", "rebootRequired", "active")}


def resume_update(directory, bundle):
    job = directory / "update-job.json"
    status = device.api("/api/updates/status")["update"]
    if not status.get("active") and not status.get("rebootRequired"):
        if job.is_file():
            try:
                verify_update(directory, bundle)
            except RuntimeError:
                if boot_status()["slot"] != json.loads(job.read_text())["before"]["slot"]:
                    raise
            else:
                raise RuntimeError("Update already booted. Use verify to confirm the new slot and prepare for relays.")
        return {"stopped": True}
    if not job.exists():
        raise RuntimeError("Unknown install in progress. Finish it on the touchscreen before retrying.")
    ticket = json.loads(job.read_text())
    if ticket["serial"] != device.serial() or ticket["bundle"] != bundle or ticket["job"] != status.get("id"):
        raise RuntimeError("Update identity changed. Investigate this job in Launchpad.")
    return ticket


def verify_update(directory, bundle):
    installed = directory / "update-installed.json"
    recovered = not installed.is_file()
    if recovered:
        job = directory / "update-job.json"
        readback = directory / "usb-readback.json"
        if not job.is_file() or not readback.is_file():
            raise RuntimeError("Missing USB readback or install job. Check Launchpad and use connect to resume monitoring.")
        ticket = json.loads(job.read_text())
        if not ticket.get("job") or json.loads(readback.read_text()) != {k: ticket[k] for k in ("serial", "before", "bundle")}:
            raise RuntimeError("The install job and device USB readback disagree. Check this PCB.")
    else:
        ticket = json.loads(installed.read_text())
    after = boot_status()
    if ticket["serial"] != device.serial() or ticket["bundle"] != bundle:
        raise RuntimeError("Installed update receipt belongs to another unit or bundle.")
    before = ticket["before"]
    if after["boot_id"] == before["boot_id"]:
        raise RuntimeError("Still on the original boot. Wait for the update restart, then verify again.")
    if (after["slot"] == before["slot"] or after["version"] != bundle["version"]
            or after["manifest_hash"] != bundle["manifest_hash"]):
        raise RuntimeError("Wrong RAUC slot or version after restart. Check for rollback in Launchpad.")
    if after["health"] != "good" or after["primary"] != after["slot"]:
        raise RuntimeError("The new slot is not yet marked good and primary. Wait for Launchpad, then verify again.")
    if recovered:
        # A reboot outside the monitoring session can lose the final Launchpad
        # reply. A pre-existing identical image in the other slot is insufficient.
        try:
            written, activated = (datetime.fromisoformat(after[key]) for key in ("installed_at", "activated_at"))
            recent = (written.tzinfo and activated.tzinfo and
                      int(job.stat().st_mtime) <= written.timestamp() <= activated.timestamp())
        except (KeyError, TypeError, ValueError):
            recent = False
        if after.get("rauc_status") != "ok" or not recent:
            raise RuntimeError("RAUC cannot confirm that this slot was installed and activated after the recorded job.")
    idle()
    return {**ticket, "after": after, "verified": True, "recovered_from_rauc": recovered}


def reset_preflight(directory):
    idle()
    connection = os.environ.get("SSH_CONNECTION", "").split()
    if len(connection) != 4:
        raise RuntimeError("Cannot identify the SSH connection for reset.")
    interface = json.loads(command("ip", "-j", "route", "get", connection[0]))[0]["dev"]
    network = command("nmcli", "-g", "GENERAL.TYPE", "device", "show", interface)
    if network not in {"ethernet", "wifi"}:
        raise RuntimeError("Use Ethernet or Wi-Fi to start factory reset.")
    usb = device.api("/api/usb-transfer")["usb"]
    if usb.get("mode") != "local" or not usb.get("localMounted"):
        raise RuntimeError("Eject USB, unplug the data cable, and disable USB Transfer before resetting.")
    mount = Path(usb["mountPoint"])
    if mount != device.ROOT.parent.parent / "user-files" or mount.is_symlink() or not mount.is_mount():
        raise RuntimeError("Cannot confirm the local Artemis User Files mount. Reset refused.")
    ssh = device.api("/api/system/ssh")["ssh"]
    if not ssh.get("available") or ssh.get("username") != "dev" or command("id", "-un") != "dev":
        raise RuntimeError("The SSH reset helper is unavailable on this image.")
    locked = command("passwd", "-S").split()[1] == "L"
    if not locked and ssh.get("mode") != "secure":
        raise RuntimeError("Set a temporary SSH password in Launchpad before retiring the legacy development login.")
    if directory.parent != device.OWNER.parent or directory.parent.is_symlink():
        raise RuntimeError("Unexpected QC storage path.")
    if (Path.home() / ".ssh").is_symlink():
        raise RuntimeError("Unexpected SSH configuration directory. Review this unit manually.")
    return {"serial": device.serial(), "interface": interface, "mount": usb["mountPoint"],
            "base_locked": locked, "receipt_usb": network == "wifi"}


def disable_ssh():
    helper = "/usr/local/sbin/artemis-ssh-access"
    command("sudo", "-n", helper, "disable")
    result = dict(line.split("=", 1) for line in command("sudo", "-n", helper, "status").splitlines() if "=" in line)
    return result.get("enabled") == "0" and result.get("disabled_on_boot") == "1"


def storage_cleared(mount):
    return (mount.is_mount() and device.ROOT.is_dir()
            and not (device.ROOT / "relay-coverage-manifest.json").exists()
            and not any((device.ROOT / "presets").glob("[0-9][0-9][0-9]/preset.json"))
            and not any((device.ROOT / name).exists() for name in device.manual_fixture.FILES)
            and not any(path.is_file() for path in mount.rglob("*")))


def factory_reset(directory, token):
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("Missing reset receipt challenge.")
    checks = reset_preflight(directory)
    if not checks["base_locked"]:
        raise RuntimeError("The legacy base account must be locked first.")
    checks["token"] = token
    device.stop_houston(device.houston_path())
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    for name in ("authorized_keys", "authorized_keys2"):
        (Path.home() / ".ssh" / name).unlink(missing_ok=True)
    try:
        device.storage_operation("/api/storage/factory-reset", {})
        checks["factory_reset"] = True
    finally:
        checks["ssh_disabled"] = disable_ssh()
    marker = device.ROOT.parent.parent / ".factory-reset-browser-pending"
    deadline = time.monotonic() + 120
    while marker.exists() and time.monotonic() < deadline:
        time.sleep(1)
    checks["browser_cleared"] = not marker.exists()
    checks["credentials_cleared"] = (ACCESS.is_dir() and command("passwd", "-S").split()[1] == "L"
        and not any(entry.name.endswith((".hash", ".configured")) for entry in ACCESS.iterdir())
        and not any((Path.home() / ".ssh" / name).exists() for name in ("authorized_keys", "authorized_keys2")))
    types = command("nmcli", "-t", "-f", "TYPE", "connection", "show").splitlines()
    checks["wifi_cleared"] = not {"802-11-wireless", "wifi"}.intersection(types)
    mount = Path(checks["mount"])
    checks["storage_cleared"] = storage_cleared(mount)
    for entry in directory.parent.iterdir():
        if re.fullmatch(r"qc-[A-Za-z0-9_-]+-U\d+", entry.name) and entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
    checks["qc_cleared"] = all(path.name == "operation.lock" for path in directory.parent.iterdir())
    if checks["receipt_usb"]:
        if not mount.is_mount():
            raise RuntimeError("User Files disappeared before reset verification. Do not ship.")
        receipt = mount / "QC-RESET.json"
        device.atomic(receipt, checks)
        command("sync", "-f", str(receipt))
        for attempt in range(30):
            try:
                device.api("/api/usb-transfer/enable", {})
                break
            except (RuntimeError, OSError):
                time.sleep(2)
    return checks
