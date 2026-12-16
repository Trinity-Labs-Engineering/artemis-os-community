"""Host half of the Artemis mass-storage update handoff."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from .hardware import ROOT
from .model import atomic_json

BUNDLE = ROOT / "build/output/artemis_os_sd_V1.1.1.raucb"
BLOCK = 4 * 1024 * 1024


@dataclass(frozen=True)
class Volume:
    device: Path
    serial: str
    mounted: Path | None


def usb_serial(device):
    for parent in (Path("/sys/class/block") / device.name).resolve().parents:
        if (parent / "idVendor").exists():
            attributes = [(parent / name).read_text().strip() for name in
                          ("idVendor", "idProduct", "manufacturer", "product", "serial")]
            if attributes[:4] == ["1d6b", "0104", "Trinity Labs", "Artemis Data Transfer"]:
                return attributes[-1].lower()
            break
    return ""


def discover(expected=None):
    output = subprocess.check_output(["lsblk", "-J", "-o", "PATH,TYPE,TRAN,FSTYPE,LABEL,RO,MOUNTPOINTS"],
                                     text=True, timeout=10)
    found = []
    for disk in json.loads(output)["blockdevices"]:
        if (disk["type"], disk["tran"], disk["fstype"], disk["label"]) != ("disk", "usb", "exfat", "ARTEMIS"):
            continue
        path = Path(disk["path"])
        serial = usb_serial(path)
        if not re.fullmatch("[0-9a-f]{8,32}", serial):
            raise ValueError("Cannot verify the ARTEMIS USB identity. Disconnect other drives and check USB Transfer.")
        mounts = [Path(value) for value in disk["mountpoints"] if value]
        if disk["ro"] or len(mounts) > 1 or disk.get("children"):
            raise ValueError("ARTEMIS must be one writable exFAT volume, mounted at most once.")
        found.append(Volume(path, serial, mounts[0] if mounts else None))
    if not found:
        return None
    if len(found) != 1 or (expected and found[0].serial != expected.lower()):
        raise ValueError("USB identity mismatch or multiple units attached. Connect only the intended Artemis USB port.")
    return found[0]


def wait_volume(serial):
    for attempt in range(20):
        volume = discover(serial)
        if volume:
            return volume
        time.sleep(.5)
    raise RuntimeError("No ARTEMIS drive appeared. Check the data cable and USB Transfer, then retry.")


def authorise_mount():
    if not shutil.which("udisksctl"):
        print("QC computer: sudo is needed to mount and eject the ARTEMIS exFAT drive.", flush=True)
        if subprocess.run(["sudo", "-v"]).returncode:
            raise RuntimeError("Mount not authorised. Use this computer's sudo login, not the pedal password. Retry the command.")


def mounted_volume(volume, directory):
    if discover(volume.serial) != volume:
        raise ValueError("USB device changed before mount. Reconnect only this unit.")
    if not volume.mounted:
        if shutil.which("udisksctl"):
            command = ["udisksctl", "mount", "-b", str(volume.device), "--no-user-interaction"]
        else:
            options = f"nosuid,nodev,noexec,uid={os.getuid()},gid={os.getgid()},umask=077"
            command = ["sudo", "-n", "mount", "-t", "exfat", "-o", options, str(volume.device), str(directory)]
        subprocess.run(command, check=True, text=True, capture_output=True, timeout=30)
    current = discover(volume.serial)
    if (not current or current.device != volume.device or not current.mounted
            or current.mounted.stat().st_dev != volume.device.stat().st_rdev):
        raise RuntimeError("Cannot confirm the ARTEMIS mount. Inspect and eject the volume before retrying.")
    return current


def eject(volume):
    if discover(volume.serial) != volume:
        raise RuntimeError("USB mount changed. Inspect the ARTEMIS drive before disconnecting it.")
    if shutil.which("udisksctl"):
        command = ["udisksctl", "unmount", "-b", str(volume.device), "--no-user-interaction"]
    else:
        command = ["sudo", "-n", "umount", "--", str(volume.mounted)]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not eject {volume.mounted}. Keep USB attached. Close open files, then unmount it on the QC computer.") from exc
    after = discover(volume.serial)
    if after is None or after.mounted:
        raise RuntimeError("USB unmount was not confirmed. Check the drive before unplugging it.")


def bundle_info(source=BUNDLE):
    if not source.is_file() or source.stat().st_size == 0:
        raise ValueError(f"Missing local update bundle: {source}")
    manifest = json.loads(subprocess.run(["rauc", "info", "--no-verify", "--output-format=json", str(source)],
                                       check=True, capture_output=True, text=True, timeout=60).stdout)
    if manifest.get("compatible") != "artemis-cm5" or manifest.get("version") != source.stem:
        raise ValueError("Wrong Artemis model or version in the local bundle manifest.")
    return {"name": source.name, "version": manifest["version"], "bytes": source.stat().st_size,
            "manifest_hash": manifest["hash"]}


def make_space(updates, size, cancel, progress):
    required = size + 1024*1024
    free = shutil.disk_usage(updates).free
    if free >= required:
        return
    installers = [path for path in updates.glob("artemis_os_*.raucb")
                  if re.fullmatch(r"artemis_os_(?:standard|sd)_V\d+(?:\.\d+)+(?: \(\d+\))?\.raucb", path.name)
                  and not path.is_symlink() and path.is_file()]
    if free + sum(path.stat().st_size for path in installers) >= required:
        for previous in sorted(installers, key=lambda path: path.stat().st_size, reverse=True):
            if cancel.is_set():
                raise InterruptedError("USB transfer cancelled.")
            progress(f"Removing previous installer {previous.name} to make space on USB")
            previous.unlink()
            if shutil.disk_usage(updates).free >= required:
                return
    raise ValueError(f"Not enough USB space. Updates needs {size/2**30:.2f} GiB free plus 1 MiB.")


def copy_bundle(source, root, cancel, progress):
    updates = root / "Updates"
    if updates.is_symlink() or not updates.is_dir() or updates.stat().st_dev != root.stat().st_dev:
        raise ValueError("Expected an existing Updates folder on the ARTEMIS drive.")
    destination = updates / source.name
    temporary = updates / (".qc-" + source.name + ".part")
    size = source.stat().st_size
    if destination.is_symlink() or temporary.is_symlink():
        raise ValueError("Unexpected link in Updates. Inspect the drive.")
    if cancel.is_set():
        raise InterruptedError("USB transfer cancelled.")
    if destination.exists():
        progress("Checking the existing update before a fresh USB transfer")
        with source.open("rb") as original, destination.open("rb") as existing:
            if hashlib.file_digest(original, "sha256").digest() != hashlib.file_digest(existing, "sha256").digest():
                raise ValueError("A different bundle has this name. Move it off the drive before retrying.")
        destination.unlink()
    temporary.unlink(missing_ok=True)
    make_space(updates, size, cancel, progress)
    digest = hashlib.sha256()
    last = -1
    try:
        with source.open("rb") as incoming, temporary.open("xb") as outgoing:
            while block := incoming.read(BLOCK):
                if cancel.is_set():
                    raise InterruptedError("USB transfer cancelled.")
                outgoing.write(block)
                digest.update(block)
                percent = outgoing.tell()*100//size
                if percent != last:
                    progress(f"Writing USB update · {percent}% · keep USB and power connected")
                    last = percent
            if outgoing.tell() != size:
                raise ValueError("Bundle size changed during the copy.")
            outgoing.flush()
            os.fsync(outgoing.fileno())
        temporary.replace(destination)
        subprocess.run(["sync", "-f", str(updates)], check=True, timeout=180, capture_output=True)
        return digest.hexdigest()
    finally:
        temporary.unlink(missing_ok=True)


def transfer(volume, cancel, progress):
    mount = Path(tempfile.mkdtemp(prefix="artemis-usb-"))
    try:
        current = mounted_volume(volume, mount)
        try:
            digest = copy_bundle(BUNDLE, current.mounted, cancel, progress)
        finally:
            if not volume.mounted or shutil.which("udisksctl"):
                progress("Flushing and unmounting ARTEMIS. Keep USB connected.")
                eject(current)
        return digest
    finally:
        if not mount.is_mount():
            mount.rmdir()


def collect_receipt(volume, unit, directory):
    mount = Path(tempfile.mkdtemp(prefix="artemis-reset-"))
    try:
        current = mounted_volume(volume, mount)
        try:
            path = current.mounted / "QC-RESET.json"
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
                raise ValueError("No factory reset receipt. Wait for reset and USB Transfer to finish starting.")
            evidence = json.loads(path.read_text())
            if evidence.get("serial") != unit["serial"] or evidence.get("token") != unit["reset_token"]:
                raise ValueError("This receipt does not match the serial and reset attempt. Do not ship.")
            atomic_json(directory / "reset-receipt.json", evidence)
            subprocess.run(["sync", "-f", str(directory)], check=True, capture_output=True, timeout=60)
            path.unlink()
            subprocess.run(["sync", "-f", str(current.mounted)], check=True, capture_output=True, timeout=60)
            return evidence
        finally:
            eject(current)
    finally:
        if not mount.is_mount():
            mount.rmdir()
