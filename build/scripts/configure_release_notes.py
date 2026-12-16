#!/usr/bin/env python3
"""Install the per-image Launchpad release announcement."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/launchpad"))
from webkiosk.release_document import read_document


def fail(message: str) -> None:
    print(f"[artemis-build] error: {message}", file=sys.stderr)
    raise SystemExit(1)


def text(value: Any, *, field: str, limit: int | None = None) -> str:
    if not isinstance(value, str) or not (cleaned := value.strip()):
        fail(f"release notes {field} must be a non-empty string")
    if limit is not None and len(cleaned) > limit:
        fail(f"release notes {field} must be at most {limit} characters")
    return cleaned


def main() -> None:
    repo_root = Path(os.environ.get("ARTEMIS_REPO_ROOT") or Path(__file__).resolve().parents[2])
    default_template = repo_root / "RELEASE_NOTES.md"
    if len(sys.argv) != 2:
        fail("usage: configure_release_notes.py ROOT_DIR")

    root_dir = Path(sys.argv[1])
    template_path = Path(os.environ.get("ARTEMIS_RELEASE_NOTES_TEMPLATE") or default_template).expanduser()
    version = text(os.environ.get("ARTEMIS_RELEASE_NOTES_VERSION", ""), field="version", limit=160)
    build_id = os.environ.get("ARTEMIS_BUILD_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,159}", build_id):
        fail("ARTEMIS_BUILD_ID must be a non-empty build identifier (at most 160 characters)")

    legacy_json = template_path.suffix.lower() == ".json"
    try:
        source = read_document(default_template if legacy_json else template_path)
        if legacy_json:
            # Existing jobs can still supply an announcement in JSON.
            override = json.loads(template_path.read_text(encoding="utf-8"))
            if not isinstance(override, dict):
                fail("release notes template must contain a JSON object")
            source.pop("pages", None)
            source.update(title=override.get("title"), changes=override.get("changes"))
    except (OSError, ValueError) as exc:
        fail(f"unable to load release notes: {exc}")

    title = text(source.get("title"), field="title", limit=160)
    changes = source.get("changes")
    if not isinstance(changes, list) or not changes:
        fail("release notes changes must be a non-empty list")
    rendered_changes = [text(change, field="changes entry") for change in changes]

    for page in source.get("pages", []):
        if image := page.get("image"):
            if not (repo_root / "release-note-images" / image["file"]).is_file():
                fail(f"release notes screenshot not found in release-note-images: {image['file']}")

    destination = root_dir / "usr" / "share" / "artemis" / "release-notes.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {**source, "schema": 1, "version": version, "build_id": build_id, "title": title, "changes": rendered_changes}
    descriptor, temporary_name = tempfile.mkstemp(prefix=".release-notes.", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as temporary:
            json.dump(payload, temporary, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.chmod(temporary_name, 0o644)
        os.replace(temporary_name, destination)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass

    print(f"[artemis-build] installed release notes for {version}")


if __name__ == "__main__":
    main()
