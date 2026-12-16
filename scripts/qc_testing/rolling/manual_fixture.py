"""The restricted Houston archive captured from PCB-006 for the manual bench."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import zipfile

NAME = "artemis-houston-manual.zip"
SHA256 = "2ed74b3b93762373f69285d1ebab9fc1837cfa3174f047b856470f0eb4e32cde"
ARCHIVE = Path(__file__).resolve().parent.parent / "fixtures" / NAME
FILES = (
    "real-pedals/l.json", "real-pedals/r.json", "pedalboards/my-pedalboard-1.json",
    *(f"presets/manual-{i}/{name}" for i in range(1, 6)
      for name in ("preset.json", "fw/firmware.json", "mixer.json")),
    "songs/manual.json", "objects/pedalboard-state.json", "objects/navigation-state.json",
    "objects/jam-state.json", "objects/session-snapshot.json",
)


def read_archive(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Manual QC archive checksum mismatch. Check the fixture and repeat verification.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sorted(archive.namelist()) != sorted("houston/data/" + name for name in FILES):
            raise ValueError("Unexpected files in the manual QC archive.")
        return {name: archive.read("houston/data/" + name) for name in FILES}


def stage(directory):
    incoming = directory / (NAME + ".part")
    read_archive(incoming)
    incoming.replace(directory / NAME)
    return {"sha256": SHA256, "files": len(FILES), "song": "Manual"}


def plan(directory, root):
    """Preflight every destination before touching the restored Houston library."""
    files = read_archive(directory / NAME)
    root = root.resolve(strict=True)
    writes = {}
    for name, data in files.items():
        path = root / name
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError(f"Unsafe manual QC destination {name}.")
        if path.exists():
            existing = json.loads(path.read_bytes())
            if existing == json.loads(data):
                continue
            # Completing Houston's welcome screen can set setupComplete on
            # an otherwise empty factory board. Check the actual contents.
            if name.startswith("pedalboards/"):
                board = existing.get("state", {})
                midi = board.get("midi") or {}
                if (existing.get("id") != "my-pedalboard-1" or existing.get("name") != "My Pedalboard 1"
                        or existing.get("color", "#F15025") != "#F15025" or board.get("library")
                        or any(midi.get(key) for key in ("devices", "messages", "data", "firm_data"))
                        or any(board.get("slots", [])) or any(board.get("fixedSlots", []))):
                    raise ValueError("A configured pedalboard already exists.")
            elif not name.startswith("objects/"):
                raise ValueError(f"Existing Houston file conflicts with {name}.")
        writes[path] = data
    return writes


def apply(writes):
    # The caller holds the device operation lock, with Houston closed and a
    # durable PRE-QC restore pointer armed until every write has been verified.
    for path, data in writes.items():
        path.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            stream.write(data)
        Path(stream.name).replace(path)
        if path.read_bytes() != data:
            raise OSError(f"Manual QC readback failed for {path.name}.")
