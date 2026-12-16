"""Read the active Houston song and collect time-bounded remote log deltas."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
from typing import Any


class RemoteError(RuntimeError):
    pass


class ArtemisRemote:
    def __init__(self, target: str, data_root: str, ssh_options: list[str] | None = None):
        self.target = target
        self.data_root = data_root.rstrip("/")
        self.ssh_options = ssh_options or []

    def _command(self, *remote_args: str) -> list[str]:
        # OpenSSH concatenates every argument after the host into one remote
        # shell command; argv boundaries are not preserved.  Quote the whole
        # command explicitly so display names and paths containing shell
        # metacharacters arrive as individual Python arguments.
        return ["ssh", *self.ssh_options, self.target, shlex.join(remote_args)]

    def run_script(
        self, script: str, *args: str, binary: bool = False,
        timeout_seconds: float | None = None,
    ) -> bytes | str:
        try:
            completed = subprocess.run(
                self._command("python3", "-", *args),
                input=script.encode("utf-8") if binary else script,
                capture_output=True,
                text=not binary,
                check=False,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise RemoteError(f"SSH state read timed out after {timeout_seconds:.2f} seconds") from exc
        if completed.returncode != 0:
            stderr = completed.stderr.decode("utf-8", "replace") if binary else completed.stderr
            raise RemoteError(f"SSH command failed: {stderr.strip()}")
        return completed.stdout

    def load_manifest(self, *, timeout_seconds: float | None = None) -> dict[str, Any]:
        script = r'''
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
jam_path = root / "objects" / "jam-state.json"
document = json.loads(jam_path.read_text(encoding="utf-8"))
payload = document.get("payload", {})
deleted = {int(value) for value in payload.get("deletedSlots", [])}
presets = []
for slot, row in enumerate(payload.get("slots", []), 1):
    if slot in deleted:
        continue
    if isinstance(row, dict) and row.get("utilityAction") is not None:
        continue
    preset_path = pathlib.Path(str(row.get("path", "")))
    preset_document = {}
    if preset_path.is_file():
        preset_document = json.loads(preset_path.read_text(encoding="utf-8"))
    firmware = {}
    for item in preset_document.get("data", []):
        candidate = preset_path.parent / str(item)
        if candidate.name == "firmware.json" and candidate.is_file():
            firmware = json.loads(candidate.read_text(encoding="utf-8"))
            break
    v1_bypass = firmware.get("v1_bypass")
    v2_bypass = firmware.get("v2_bypass")
    if preset_document.get("type") == "Snapshot":
        kind, v1_bypass, v2_bypass = "virtual", False, False
    elif isinstance(v1_bypass, bool) and isinstance(v2_bypass, bool):
        kind = "analog" if v1_bypass and v2_bypass else "virtual"
    else:
        data_files = [str(value).lower() for value in preset_document.get("data", [])]
        kind = "virtual" if any("virtual-" in value for value in data_files) else "analog"
    presets.append({
        "slot": slot,
        "name": str(row.get("name") or preset_document.get("name") or f"Preset {slot}"),
        "kind": kind,
        "path": str(preset_path),
        "v1_bypass": v1_bypass,
        "v2_bypass": v2_bypass,
    })
midi_path = root / "objects" / "midi-in-state.json"
midi = {}
if midi_path.is_file():
    midi = json.loads(midi_path.read_text(encoding="utf-8")).get("payload", {})
print(json.dumps({
    "source": str(jam_path),
    "selected_preset": payload.get("selectedPreset"),
    "active_song_id": str(payload.get("songId") or ""),
    "active_song_name": payload.get("activeSongName") or payload.get("songName") or "Current Jam Song",
    "midi": midi,
    "presets": presets,
}))
'''
        raw = self.run_script(script, self.data_root, timeout_seconds=timeout_seconds)
        assert isinstance(raw, str)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RemoteError(f"Device returned invalid song metadata: {raw[:300]}") from exc

    def load_setlist_manifest(self, selector: str) -> dict[str, Any]:
        """Resolve a stored setlist and all of its songs on the device.

        The returned document is deliberately self-contained.  The runner
        uses SSH only for discovery and evidence collection; every activation
        still travels through the configured MIDI input.
        """

        script = r'''
import json, pathlib, sys

root = pathlib.Path(sys.argv[1])
selector = str(sys.argv[2]).strip()
selector_key = selector.casefold()

def read_json(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}

def text(value):
    return str(value or "").strip()

def object_id(payload, path):
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    return text(payload.get("id") or metadata.get("id") or path.stem)

def resolve_path(value, owner, folder):
    raw = text(value)
    if not raw:
        return None
    candidate = pathlib.Path(raw)
    choices = [candidate] if candidate.is_absolute() else [owner.parent / candidate, root / candidate, root / folder / candidate]
    return next((path.resolve() for path in choices if path.is_file()), choices[0].resolve())

def preset_kind(preset_path, preset_document):
    if preset_document.get("type") == "Snapshot":
        return "virtual", False, False
    firmware = {}
    for item in preset_document.get("data", []):
        candidate = resolve_path(item, preset_path, "presets")
        if candidate is not None and candidate.name == "firmware.json" and candidate.is_file():
            firmware = read_json(candidate)
            break
    v1_bypass = firmware.get("v1_bypass")
    v2_bypass = firmware.get("v2_bypass")
    if isinstance(v1_bypass, bool) and isinstance(v2_bypass, bool):
        return "analog" if v1_bypass and v2_bypass else "virtual", v1_bypass, v2_bypass
    data_files = [text(value).lower() for value in preset_document.get("data", [])]
    kind = "virtual" if any("virtual-" in value for value in data_files) else "analog"
    return kind, v1_bypass, v2_bypass

setlist_paths = sorted((root / "setlists").rglob("*.json"))
matches = []
available = []
for path in setlist_paths:
    try:
        payload = read_json(path)
    except Exception:
        continue
    if text(payload.get("type")).lower() != "setlist":
        continue
    available.append({
        "name": text(payload.get("name")) or path.stem,
        "id": object_id(payload, path),
        "path": str(path.resolve()),
    })
    candidates = {
        text(path), text(path.resolve()), path.name, path.stem,
        text(payload.get("name")), object_id(payload, path),
    }
    if selector in candidates or selector_key in {candidate.casefold() for candidate in candidates}:
        matches.append((path.resolve(), payload))

if len(matches) != 1:
    raise SystemExit(f"Setlist selector {selector!r} matched {len(matches)} setlists. Available: {available}")

setlist_path, setlist = matches[0]
summaries = setlist.get("current_setlist_songs", setlist.get("currentSetlistSongs", []))
summaries = summaries if isinstance(summaries, list) else []
song_values = setlist.get("song_paths", setlist.get("data", []))
song_values = song_values if isinstance(song_values, list) else []
embedded_songs = setlist.get("songs", [])
embedded_songs = embedded_songs if isinstance(embedded_songs, list) else []
entry_count = max(len(song_values), len(summaries), len(embedded_songs))
songs = []

for song_index in range(entry_count):
    raw_song = embedded_songs[song_index] if song_index < len(embedded_songs) else None
    raw_path = song_values[song_index] if song_index < len(song_values) else ""
    if isinstance(raw_path, dict) and not isinstance(raw_song, dict):
        raw_song = raw_path
        raw_path = raw_path.get("path", "")
    summary = summaries[song_index] if song_index < len(summaries) and isinstance(summaries[song_index], dict) else {}
    song_path = resolve_path(raw_path or summary.get("path", ""), setlist_path, "songs")
    if song_path is not None and song_path.is_file():
        song = read_json(song_path)
    elif isinstance(raw_song, dict):
        song = raw_song
        song_path = pathlib.Path(text(song.get("path")) or f"<embedded-song-{song_index + 1}>")
    else:
        raise SystemExit(f"Setlist entry {song_index + 1} does not resolve to a song file")

    deleted = {int(value) for value in song.get("deleted_slots", song.get("deletedSlots", []))}
    utilities_by_slot = {}
    ui_presets = song.get("ui_presets", song.get("presets", []))
    ui_presets = ui_presets if isinstance(ui_presets, list) else []
    for position, utility in enumerate(ui_presets, 1):
        if not isinstance(utility, dict) or utility.get("utilityAction") is None:
            continue
        slot = utility.get("id", position)
        if isinstance(slot, int) and 1 <= slot <= 5:
            utilities_by_slot[slot] = utility["utilityAction"]
    for utility in song.get("utility_presets", []):
        if not isinstance(utility, dict):
            continue
        slot = utility.get("id")
        action = utility.get("utilityAction")
        if isinstance(slot, int) and 1 <= slot <= 5 and action is not None:
            utilities_by_slot[slot] = action

    preset_values = song.get("preset_paths", song.get("data", []))
    preset_values = preset_values if isinstance(preset_values, list) else []
    presets = []
    for slot in range(1, 6):
        if slot in deleted or slot in utilities_by_slot:
            continue
        row = ui_presets[slot - 1] if slot <= len(ui_presets) and isinstance(ui_presets[slot - 1], dict) else {}
        value = preset_values[slot - 1] if slot <= len(preset_values) else row.get("path", "")
        if isinstance(value, dict):
            row = value
            value = value.get("path", "")
        preset_path = resolve_path(value or row.get("path", ""), song_path, "presets")
        if preset_path is None or not preset_path.is_file():
            continue
        preset_document = read_json(preset_path)
        kind, v1_bypass, v2_bypass = preset_kind(preset_path, preset_document)
        presets.append({
            "slot": slot,
            "name": text(row.get("name") or preset_document.get("name") or f"Preset {slot}"),
            "kind": kind,
            "path": str(preset_path),
            "v1_bypass": v1_bypass,
            "v2_bypass": v2_bypass,
        })

    next_song_slot = next((
        slot for slot, action in utilities_by_slot.items()
        if action == "Next Song"
    ), None)
    default_slot = summary.get(
        "defaultPresetSlot",
        song.get("default_preset_slot", song.get("defaultPresetSlot", 1)),
    )
    songs.append({
        "index": song_index + 1,
        "entry_id": text(summary.get("id")) or f"entry-{song_index + 1}",
        "id": text(summary.get("songId")) or object_id(song, song_path),
        "name": text(summary.get("name") or song.get("name")) or f"Song {song_index + 1}",
        "path": str(song_path),
        "default_preset_slot": int(default_slot),
        "next_song_slot": next_song_slot,
        "deleted_slots": sorted(deleted),
        "presets": presets,
    })

map_path = root / "midi" / "map.md"
setlist_address = None
expected_label = f"Load Setlist: {text(setlist.get('name')) or setlist_path.stem}"
if map_path.is_file():
    for raw_line in map_path.read_text(encoding="utf-8").splitlines():
        address, separator, label = raw_line.partition(":")
        if not separator or label.strip() != expected_label or "," not in address:
            continue
        left, right = address.split(",", 1)
        try:
            controller, value = int(left.strip()), int(right.strip())
        except ValueError:
            continue
        if 0 <= controller <= 127 and 0 <= value <= 127:
            setlist_address = {"controller": controller, "value": value}
            break
if setlist_address is None:
    raise SystemExit(f"No MIDI receive-map entry named {expected_label!r} exists in {map_path}")

midi_path = root / "objects" / "midi-in-state.json"
midi = read_json(midi_path).get("payload", {}) if midi_path.is_file() else {}
print(json.dumps({
    "mode": "setlist",
    "source": str(setlist_path),
    "setlist": {
        "id": object_id(setlist, setlist_path),
        "name": text(setlist.get("name")) or setlist_path.stem,
        "path": str(setlist_path),
        "midi": setlist_address,
    },
    "active_song_name": songs[0]["name"] if songs else "",
    "midi": midi,
    "songs": songs,
}))
'''
        raw = self.run_script(script, self.data_root, selector)
        assert isinstance(raw, str)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RemoteError(f"Device returned invalid setlist metadata: {raw[:300]}") from exc

    def log_snapshot(self) -> dict[str, Any]:
        script = r'''
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
result = {}
if root.is_dir():
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        stat = path.stat()
        result[str(path)] = {"size": stat.st_size, "inode": stat.st_ino, "mtime_ns": stat.st_mtime_ns}
print(json.dumps(result))
'''
        raw = self.run_script(script, f"{self.data_root}/logs/houston")
        assert isinstance(raw, str)
        return json.loads(raw)

    def collect_log_deltas(self, snapshot: dict[str, Any], destination: Path) -> None:
        snapshot_json = json.dumps(snapshot, separators=(",", ":"))
        script = f'''
import io, json, pathlib, sys, tarfile, time
root = pathlib.Path(sys.argv[1])
before = json.loads({snapshot_json!r})
manifest = {{"root": str(root), "files": []}}
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            stat = path.stat()
            old = before.get(str(path), {{}})
            offset = int(old.get("size", 0)) if old.get("inode") == stat.st_ino and stat.st_size >= int(old.get("size", 0)) else 0
            if stat.st_size <= offset:
                continue
            with path.open("rb") as stream:
                stream.seek(offset)
                payload = stream.read()
            relative = str(path.relative_to(root))
            info = tarfile.TarInfo(relative)
            info.size = len(payload)
            info.mtime = int(time.time())
            archive.addfile(info, io.BytesIO(payload))
            manifest["files"].append({{"path": str(path), "captured_from_byte": offset, "captured_bytes": len(payload)}})
    payload = json.dumps(manifest, indent=2).encode("utf-8")
    info = tarfile.TarInfo("log_capture_manifest.json")
    info.size = len(payload)
    info.mtime = int(time.time())
    archive.addfile(info, io.BytesIO(payload))
'''
        payload = self.run_script(script, f"{self.data_root}/logs/houston", binary=True)
        assert isinstance(payload, bytes)
        destination.write_bytes(payload)

    def latest_activation_cursor(self) -> str:
        """Return a chronological cursor that survives backend activation-ID resets."""

        payload = self._activation_after_script()
        raw = self.run_script(payload, f"{self.data_root}/logs/houston", "", "", "-1")
        assert isinstance(raw, str)
        return str(json.loads(raw).get("latestActivationCursor", ""))

    def activation_timing_after(
        self,
        cursor: str,
        song_id: str,
        slot: int,
    ) -> dict[str, Any]:
        """Read the device timing record produced by one just-finished command."""

        raw = self.run_script(
            self._activation_after_script(),
            f"{self.data_root}/logs/houston",
            cursor,
            str(song_id),
            str(int(slot)),
        )
        assert isinstance(raw, str)
        return json.loads(raw)

    @staticmethod
    def _activation_after_script() -> str:
        # Only the tail is needed: the runner calls this after each bounded
        # transition, before another measured activation can be sent.
        return r'''
import datetime, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
after = sys.argv[2]
song_id = sys.argv[3]
slot = int(sys.argv[4])
latest = ""
matches = []
for path in (root.glob("uart-command-history.jsonl*") if root.is_dir() else []):
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - 2 * 1024 * 1024))
            payload = stream.read()
        if size > len(payload):
            payload = payload.split(b"\n", 1)[-1]
        for line in payload.splitlines():
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("event") != "prepared_scene.activation":
                continue
            try:
                candidate = datetime.datetime.fromisoformat(row["timestamp"]).astimezone(
                    datetime.timezone.utc).isoformat(timespec="microseconds")
            except (KeyError, TypeError, ValueError):
                continue
            latest = max(latest, candidate)
            if candidate > after and str(row.get("songId", "")) == song_id and int(row.get("slot", -1)) == slot:
                matches.append((candidate, row))
    except OSError:
        pass
record = min(matches, key=lambda item: item[0])[1] if matches else None
print(json.dumps({"latestActivationCursor": latest, "record": record}))
'''

    def close_master(self) -> None:
        if os.environ.get("ARTEMIS_SSH_CONTROL_PATH"):
            return  # The QC orchestrator owns this shared authenticated session.
        subprocess.run(
            ["ssh", *self.ssh_options, "-O", "exit", self.target],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
