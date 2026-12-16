#!/usr/bin/env python3
"""Release metadata must retain gitlink revisions for omitted source trees."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "build/scripts/generate_release_manifest.py"
SPEC = importlib.util.spec_from_file_location("generate_release_manifest", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def gitlink(path: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", f"HEAD:{path}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_dematerialized_guitarix_uses_outer_gitlink() -> None:
    assert MODULE.source_revision(REPO_ROOT, "src/guitarix") == gitlink("src/guitarix")


if __name__ == "__main__":
    test_dematerialized_guitarix_uses_outer_gitlink()
    print("release manifest gitlink test passed")
