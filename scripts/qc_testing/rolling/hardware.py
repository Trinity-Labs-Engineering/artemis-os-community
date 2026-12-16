"""Hardware adapters. No commands execute until their methods are called."""
from __future__ import annotations

import importlib.util
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

from . import manual_fixture
from .model import atomic_json, relay_verdict
from .terminal import explain, plain

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
HARNESS = ROOT / "scripts/preset_switching_test"
ARCHIVE_HELPER = ROOT / "src/launchpad/webkiosk/user_archive.py"
DEFAULT_CONFIG = {
    "user": "dev", "ip_prefix": "192.168.1", "midi_port": "X18/XR18",
    "jack_device": "X18/XR18 Multichannel",
    "capture_inputs": [2, 3, 4, 5, 6, 7, 8],
    "mixer_host": "192.168.1.1", "mixer_interface": "wlan0", "mixer_wifi": "XR18-65-BE-EF",
    "settle_seconds": .3, "measure_seconds": .3,
    "power_off_seconds": None,  # The single default lives in repository-root QC_CONFIG.json.
}
CALIBRATION = [0, 1, 2, 3, 4, 5, 6, 7, 8, 407, 526, 635]


def source_hashes():
    paths = [*HERE.glob("*.py"), HERE.parent / "rolling_qc.py", ARCHIVE_HELPER, manual_fixture.ARCHIVE,
             HARNESS / "relay_tones.py", HARNESS / "populate.py", HARNESS / "relay_jack.py",
             HARNESS / "relay_test.py", HARNESS / "relay_signatures.py",
             HARNESS / "xr18_routing.py"]
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}


def configuration(path=None):
    data = dict(DEFAULT_CONFIG)
    for source in [ROOT / "QC_CONFIG.json", *([Path(path)] if path else [])]:
        supplied = json.loads(source.read_text())
        if set(supplied) - set(data):
            raise ValueError("Unknown configuration keys: " + ", ".join(sorted(set(supplied) - set(data))))
        data.update(supplied)
    inputs = data["capture_inputs"]
    if (not isinstance(inputs, list) or len(inputs) != 7 or len(set(inputs)) != 7 or
            any(type(i) is not int or not 1 <= i <= 8 for i in inputs)):
        raise ValueError("capture_inputs must contain seven distinct XR18 inputs in 1..8.")
    for key in ("settle_seconds", "measure_seconds"):
        if not isinstance(data[key], (int, float)) or not .1 <= data[key] <= 10:
            raise ValueError(f"{key} must be between 0.1 and 10 seconds.")
    if type(data["power_off_seconds"]) is not int or not 1 <= data["power_off_seconds"] <= 3600:
        raise ValueError("power_off_seconds must be an integer between 1 and 3600.")
    for key in ("user", "ip_prefix", "midi_port", "jack_device", "mixer_host", "mixer_interface", "mixer_wifi"):
        if not isinstance(data[key], str) or "\n" in data[key] or "\x00" in data[key]:
            raise ValueError(f"Invalid {key}.")
    return data


def target(value, config):
    user, host = value.split("@", 1) if "@" in value else (config["user"], value)
    if host.isdigit():
        host = config["ip_prefix"] + "." + host
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*", user):
        raise ValueError("Invalid SSH user.")
    address = ipaddress.IPv4Address(host)
    return user + "@" + str(address)


class Session:
    def __init__(self, target, control):
        self.target = target
        self.control = str(control)
        self.options = ["-o", f"ControlPath={control}", "-o", "ControlMaster=auto",
                        "-o", "ControlPersist=600", "-o", "ConnectTimeout=10",
                        "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
                        "-o", "StrictHostKeyChecking=ask"]
        self.port = None

    def connect(self):
        # Interactive OpenSSH uses /dev/tty. Never capture or persist a password.
        with tempfile.TemporaryFile(mode="w+") as diagnostic:
            result = subprocess.run(["ssh", *self.options, "-M", "-N", "-f", self.target],
                                    stderr=diagnostic)
            diagnostic.seek(0)
            reason = plain(diagnostic.read())
        if result.returncode:
            hint = "Check the address, power and Ethernet connection, then retry add."
            if "refused" in reason.lower():
                hint = "Enable SSH on this unit, then retry add. No QC test has started."
            elif "permission denied" in reason.lower():
                hint = "SSH is running, but login was rejected. Check the dev password or installed SSH key."
            elif "host key" in reason.lower():
                hint = "Confirm this unit's identity and resolve the SSH host-key warning before retrying."
            raise RuntimeError(f"Cannot log in to {self.target}. {hint}\nSSH: {reason or 'connection failed'}")

    def alive(self):
        return subprocess.run(["ssh", *self.options, "-O", "check", self.target],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0

    def command(self, *args):
        return ["ssh", *self.options, "-o", "BatchMode=yes", self.target, shlex.join(map(str, args))]

    def run(self, *args, timeout=900):
        result = subprocess.run(self.command(*args), stdin=subprocess.DEVNULL,
                                text=True, capture_output=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError(f"SSH command failed: {result.stderr[-3000:]}")
        return result.stdout

    def upload(self, source, destination):
        with Path(source).open("rb") as stream:
            result = subprocess.run(["ssh", *self.options, "-o", "BatchMode=yes", self.target,
                                     "cat > " + shlex.quote(str(destination))],
                                    stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace")[-3000:])

    def download(self, source, destination):
        with Path(destination).open("wb") as stream:
            result = subprocess.run(self.command("cat", source), stdin=subprocess.DEVNULL, stdout=stream,
                                    stderr=subprocess.PIPE, timeout=180)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace")[-3000:])

    def action(self, action, remote, serial="", duration=None, *, bundle=None, token=None):
        args = ["python3", str(remote / "device.py"), action, "--directory", str(remote),
                "--run-id", remote.name, "--serial", serial]
        if duration is not None:
            args += ["--duration", str(duration)]
        if bundle is not None:
            args += ["--bundle", json.dumps(bundle)]
        if token:
            args += ["--token", token]
        return json.loads(self.run(*args))

    def lock_legacy_password(self, serial):
        if self.run("cat", "/proc/device-tree/serial-number").strip("\x00\n") != serial:
            raise RuntimeError("Wrong serial. Password retirement cancelled.")
        print("Retiring the legacy dev login on this PCB. Enter the pedal's sudo password if prompted.")
        subprocess.run(["ssh", *self.options, "-o", "BatchMode=yes", "-tt", self.target,
                        "sudo -k /usr/sbin/usermod --password '!' dev"], check=True, timeout=120)

    def forward(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        spec = f"127.0.0.1:{self.port}:127.0.0.1:8765"
        subprocess.run(["ssh", *self.options, "-O", "forward", "-L", spec, self.target],
                       stdin=subprocess.DEVNULL, check=True, capture_output=True)
        return f"http://127.0.0.1:{self.port}/rpc"

    def unforward(self):
        if self.port:
            spec = f"127.0.0.1:{self.port}:127.0.0.1:8765"
            subprocess.run(["ssh", *self.options, "-O", "cancel", "-L", spec, self.target],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.port = None

    def close(self):
        self.unforward()
        subprocess.run(["ssh", *self.options, "-O", "exit", self.target],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def deploy(session, remote):
    session.run("mkdir", "-p", str(remote))
    for filename in ("manual_fixture.py", "device.py", "thermal.py", "service.py"):
        session.upload(HERE / filename, remote / filename)
    session.upload(HARNESS / "populate.py", remote / "populate.py")
    session.upload(ARCHIVE_HELPER, remote / "qc_user_archive.py")


def run_job(command, log_path, cancel, progress, timeout=1800, guard=None):
    """The stdin lease also stops the test child if this controller is killed."""
    process = subprocess.Popen([sys.executable, str(HERE / "guard.py"), "--timeout", str(timeout),
                                "--", *map(str, command)], cwd=ROOT, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    reader_errors = []
    with Path(log_path).open("w") as log:
        def read():
            try:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    progress(line.rstrip())
            except Exception as exc:
                reader_errors.append(exc)
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        last_guard = 0.0
        try:
            while process.poll() is None:
                if cancel.is_set():
                    raise InterruptedError("Operator cancelled the job.")
                if reader_errors:
                    raise reader_errors[0]
                if guard and time.monotonic() - last_guard > 3:
                    guard()
                    last_guard = time.monotonic()
                time.sleep(.2)
            reader.join(timeout=5)
            if reader_errors:
                raise reader_errors[0]
            if process.returncode:
                tail = [line for line in Path(log_path).read_text(errors="replace").splitlines() if line.strip()][-9:]
                if tail and tail[-1].startswith("First failure:"):
                    tail.insert(0, tail.pop())
                else:
                    tail = tail[-4:]
                reason = "\n".join(tail)[-1800:]
                raise RuntimeError(f"{Path(log_path).stem} failed (exit {process.returncode}). "
                                   f"{reason or 'No diagnostic output.'}\nFull log: {log_path}")
        finally:
            process.stdin.close()  # EOF triggers bounded, graceful SIGINT to the owned child.
            try:
                process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
            reader.join(timeout=5)
            process.stdout.close()


class Rig:
    def __init__(self, config, batch_directory):
        self.config = config
        self.directory = Path(batch_directory)
        self.network_changed = False
        spec = importlib.util.spec_from_file_location("qc_xr18_routing", HARNESS / "xr18_routing.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.capture = [f"{config['jack_device']}:capture_AUX{i-1}" for i in config["capture_inputs"]]
        self.playback = [f"{config['jack_device']}:playback_AUX{i}" for i in range(6)]

    def mixer(self):
        return self.module.Mixer(self.config["mixer_host"], self.config["mixer_interface"] or None)

    def audio_guard(self, allow_test=False):
        result = subprocess.check_output(["jack_lsp", "-c"], text=True,
                                         env=dict(os.environ, JACK_NO_START_SERVER="1"))
        current = None
        found = set()
        for line in result.splitlines():
            if line and not line[0].isspace():
                current = line.strip()
                found.add(current)
            elif current in self.capture + self.playback and line.strip():
                if not (allow_test and line.strip().startswith("artemis_relay_tags:")):
                    raise RuntimeError(f"Audio rig is already connected to another client: {line.strip()}. "
                                       "Close/disconnect that stream before QC; nothing was disconnected for you.")
        missing = set(self.capture + self.playback) - found
        if missing:
            raise RuntimeError("Missing XR18 JACK ports: " + ", ".join(sorted(missing)))

    def wifi_name(self):
        text = subprocess.check_output(["iwctl", "station", self.config["mixer_interface"], "show"], text=True)
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
        match = re.search(r"Connected network\s+(.+)", text)
        return match.group(1).strip() if match else ""

    def ensure_network(self, host):
        desired = self.config["mixer_wifi"]
        if not desired:
            return
        current = self.wifi_name()
        if current == desired:
            return
        route = json.loads(subprocess.check_output(["ip", "-j", "route", "get", host], text=True))
        if not route or route[0].get("dev") == self.config["mixer_interface"]:
            raise RuntimeError("Device SSH uses the mixer Wi-Fi interface. Connect the QC host to the "
                               "device LAN by Ethernet before switching to the XR18 access point.")
        state_path = self.directory / "network-before.json"
        if not self.network_changed:
            atomic_json(state_path, {"network": current, "interface": self.config["mixer_interface"]})
            self.network_changed = True
        station = ["iwctl", "station", self.config["mixer_interface"]]
        # iwd's network list can be stale after the mixer is powered on.
        scan = subprocess.run([*station, "scan"], capture_output=True, text=True, timeout=10)
        deadline = time.monotonic() + 10
        while True:
            networks = subprocess.run([*station, "get-networks"], capture_output=True, text=True, timeout=5)
            if desired in plain(networks.stdout):
                break
            if time.monotonic() >= deadline:
                reason = plain(networks.stderr) or plain(scan.stderr)
                raise RuntimeError(f"XR18 Wi-Fi {desired!r} is not visible after scanning. "
                                   "Power on the mixer and set its network switch to Access Point; then retry this unit. "
                                   + (f"Wi-Fi: {reason}" if reason else ""))
            time.sleep(1)
        try:
            subprocess.run([*station, "connect", desired], check=True, timeout=30,
                           capture_output=True, text=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"Could not join XR18 Wi-Fi {desired!r}: {explain(exc)}. "
                               "Check Access Point mode and retry; no relay test has started.") from exc
        deadline = time.monotonic() + 15
        while self.wifi_name() != desired:
            if time.monotonic() >= deadline:
                raise RuntimeError("XR18 Wi-Fi did not finish connecting. Check Access Point mode and retry.")
            time.sleep(.5)

    def configure(self, directory, host):
        self.audio_guard()
        self.ensure_network(host)
        mixer = self.mixer()
        try:
            info = mixer.get("/xinfo")
            if len(info) < 3 or info[2] not in {"XR18", "X18"}:
                raise RuntimeError("The mixer address is not an XR18/X18.")
            routes = mixer.routes()
            for i in self.config["capture_inputs"]:
                if routes[f"/routing/usb/{i:02d}"] != [i-1, 0]:
                    raise RuntimeError(f"XR18 USB capture {i} must use physical Input {i}, AIN tap.")
            headamps = {}
            for i in self.config["capture_inputs"]:
                phantom = mixer.get(f"/headamp/{i:02d}/phantom")
                headamps[str(i)] = {"phantom": phantom, "gain": mixer.get(f"/headamp/{i:02d}/gain")}
                if phantom != [0]:
                    raise RuntimeError(f"Turn off phantom power on XR18 Input {i} before connecting Artemis.")
            backup = Path(directory) / "xr18-before.json"
            if backup.exists():
                raise RuntimeError("Mixer backup already exists for this attempt; recover, then retry.")
            atomic_json(backup, {"mixer": info, "routes": routes, "headamps": headamps})
            mixer.apply_aux({f"/routing/aux/{i:02d}": [37+i, 0] for i in range(1, 7)})
            atomic_json(Path(directory) / "xr18-configured.json", {"mixer": info, "routes": mixer.routes()})
        finally:
            mixer.socket.close()

    def restore(self, directory):
        backup = Path(directory) / "xr18-before.json"
        if not backup.exists():
            return
        before = json.loads(backup.read_text())
        mixer = self.mixer()
        try:
            if mixer.get("/xinfo")[1:3] != before["mixer"][1:3]:
                raise RuntimeError("Refusing to restore a different mixer.")
            mixer.apply_aux(before["routes"])
            actual = mixer.routes()
            if actual != before["routes"]:
                raise RuntimeError("Mixer route restoration did not match its backup.")
            atomic_json(Path(directory) / "xr18-restored.json", {"routes": actual})
        finally:
            mixer.socket.close()

    def restore_network(self):
        path = self.directory / "network-before.json"
        if self.network_changed and path.exists():
            state = json.loads(path.read_text())
            if state["network"]:
                subprocess.run(["iwctl", "station", state["interface"], "connect", state["network"]],
                               check=True, timeout=30, capture_output=True)
            else:
                subprocess.run(["iwctl", "station", state["interface"], "disconnect"],
                               check=True, timeout=30, capture_output=True)


def phase1(session, remote, directory, serial, rig, cancel, progress):
    directory = Path(directory)
    phase_started = time.monotonic()
    started = None
    elapsed = 0
    passed = False
    cleanup_errors = []
    warnings = []
    detail = "Preparation incomplete"
    attempted_prepare = False
    try:
        hashes = source_hashes()
        atomic_json(directory / "source-hashes.json", hashes)
        progress("Checking audio ports and connecting to the XR18; scanning Wi-Fi may take 10 seconds")
        rig.configure(directory, session.target.split("@", 1)[1])
        if cancel.is_set():
            raise InterruptedError("Cancelled before device preparation.")
        attempted_prepare = True
        progress("Backing up the original library and preparing 647 presets; leave the unit powered")
        state = session.action("prepare", remote, serial)
        atomic_json(directory / "device-prepared.json", state)
        for name in ("archive.json", "state.json", "config-before.tar.gz"):
            session.download(remote / name, directory / name)
        session.download("/data/artemis/houston/data/relay-coverage-manifest.json", directory / "manifest.json")
        rpc_url = session.forward()
        started = time.monotonic()
        progress("Testing both physical MIDI ports and Off/Receive/Thru behaviour")
        run_job([sys.executable, HERE / "midi.py", "--manifest", directory / "manifest.json",
                 "--rpc-url", rpc_url, "--port", rig.config["midi_port"], "--output", directory / "midi.json"],
                directory / "midi.log", cancel, progress, timeout=180, guard=rig.audio_guard)
        midi = json.loads((directory / "midi.json").read_text())
        if not midi.get("passed") or not midi.get("complete"):
            raise RuntimeError("MIDI evidence incomplete.")
        base = [sys.executable, HARNESS / "relay_tones.py", "--manifest", directory / "manifest.json",
                "--rpc-url", rpc_url, "--midi-port", rig.config["midi_port"], "--midi-channel", "1",
                "--capture-ports", ",".join(rig.capture), "--playback-ports", ",".join(rig.playback),
                "--settle", str(rig.config["settle_seconds"]), "--measure", str(rig.config["measure_seconds"]),
                "--restore-path", "/data/artemis/houston/data/presets/000/preset.json"]
        for stage, indices in [("calibration", CALIBRATION), ("relay", None)]:
            folder = directory / stage
            command = base + ["--results-dir", folder]
            if indices:
                command += ["--indices", ",".join(map(str, indices))]
            progress(f"Starting {stage}")
            timeout = 1800 + (len(indices) if indices else 647) * max(
                0, rig.config["settle_seconds"] + rig.config["measure_seconds"] - .6)
            run_job(command, directory / f"{stage}.log", cancel, progress,
                    timeout=timeout, guard=lambda: rig.audio_guard(allow_test=True))
            files = list(folder.glob("tones_*/run.json"))
            if len(files) != 1:
                raise RuntimeError("Ambiguous or missing relay artifact.")
            warnings.extend(f"{stage}: {w}" for w in relay_verdict(
                json.loads(files[0].read_text()), len(indices) if indices else 647))
        if source_hashes() != hashes:
            raise RuntimeError("QC source changed during this attempt; freeze the checkout and retry.")
        elapsed = time.monotonic() - started
        passed, detail = True, "647/647 relay states, 240/240 five-loop arrangements, and MIDI modes passed"
    except Exception as exc:
        detail = explain(exc)
        progress("Phase 1 stopped: " + detail)
    finally:
        if started and not elapsed:
            elapsed = time.monotonic() - started
        # Both restorations are attempted independently, including cancellation/failure.
        if attempted_prepare:
            try:
                progress("Restoring the original device library; leave power and network connected")
                state = session.action("restore", remote, serial)
                atomic_json(directory / "device-restored.json", state)
                if state.get("restored") is not True:
                    raise RuntimeError("Device archive restoration was not confirmed.")
                if not passed:
                    session.action("release", remote, serial)
            except Exception as exc:
                cleanup_errors.append("Device recovery required: " + str(exc))
        try:
            rig.restore(directory)
        except Exception as exc:
            cleanup_errors.append("Mixer recovery required: " + str(exc))
        try:
            session.unforward()
        except Exception as exc:
            cleanup_errors.append("SSH forward cleanup failed: " + str(exc))
        # Match the whole automatic Phase 1, including preparation/restoration,
        # but excluding SSH enrollment and all operator swap/manual delays.
        elapsed = time.monotonic() - phase_started
    if cleanup_errors:
        detail += "; " + "; ".join(cleanup_errors)
    return passed, elapsed, detail, not cleanup_errors, warnings
