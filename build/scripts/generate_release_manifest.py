#!/usr/bin/env python3
"""Generate the public JSON metadata for an Artemis RAUC release bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path


SOURCE_REPOSITORIES = {
    "artemis_os": ".",
    "houston": "src/houston",
    "launchpad": "src/launchpad",
    "artemis_fw": "src/artemis-fw",
    "guitarix": "src/guitarix",
    "groovebox": "src/groovebox",
    "juce": "src/juce",
    "surge_xt": "src/groovebox/third_party/surge-xt",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an S3-ready release.json for a RAUC bundle."
    )
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--channel", default="development")
    parser.add_argument("--compatible", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build-id", required=True, help="Build ID embedded in the bundled image; must match exactly.")
    parser.add_argument(
        "--bundle-url",
        help="Published bundle URL; defaults to the bundle filename.",
    )
    parser.add_argument("--notes-url", help="Optional public release-notes URL.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Artemis OS checkout used to record source revisions.",
    )
    parser.add_argument(
        "--released-at",
        help="UTC ISO-8601 timestamp; defaults to the current time.",
    )
    return parser.parse_args()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_revision(repo: Path) -> str:
    if not repo.is_dir() or not (repo / ".git").exists():
        return "unknown"
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                f"safe.directory={repo.resolve()}",
                "-C",
                str(repo),
                "rev-parse",
                "HEAD",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return "unknown"
    revision = result.stdout.strip().lower()
    if len(revision) == 40 and all(char in "0123456789abcdef" for char in revision):
        return revision
    return "unknown"


def git_tree_revision(repo: Path, relative_path: Path) -> str:
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                f"safe.directory={repo.resolve()}",
                "-C",
                str(repo),
                "rev-parse",
                f"HEAD:{relative_path.as_posix()}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return "unknown"
    revision = result.stdout.strip().lower()
    if len(revision) == 40 and all(char in "0123456789abcdef" for char in revision):
        return revision
    return "unknown"


def source_revision(repo_root: Path, relative_path: str) -> str:
    source = repo_root / relative_path
    revision = git_revision(source)
    if revision != "unknown":
        return revision

    # Artifact-only image builders intentionally leave large submodules such
    # as Guitarix dematerialized. Recover their pinned commit from the nearest
    # materialized parent repository's gitlink instead of reporting the outer
    # repository HEAD for an empty submodule directory.
    parent = source.parent
    while parent == repo_root or repo_root in parent.parents:
        if (parent / ".git").exists():
            return git_tree_revision(parent, source.relative_to(parent))
        parent = parent.parent
    return "unknown"


def released_at(value: str | None) -> str:
    if value is None:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z"
        )
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise SystemExit(f"invalid --released-at timestamp: {value}") from error
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise SystemExit("--released-at must include the UTC timezone")
    return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def validate_text(name: str, value: str) -> None:
    if not value or "\n" in value or "\r" in value:
        raise SystemExit(f"{name} must be a non-empty single-line value")


def write_json_atomic(output: Path, manifest: dict[str, object]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", dir=output.parent, text=True
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as destination:
            json.dump(manifest, destination, indent=2, sort_keys=False)
            destination.write("\n")
            destination.flush()
            os.fsync(destination.fileno())
        os.chmod(temporary_name, 0o644)
        os.replace(temporary_name, output)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def main() -> None:
    args = parse_args()
    bundle = args.bundle.resolve()
    output = args.output.resolve()
    repo_root = args.repo_root.resolve()

    if not bundle.is_file():
        raise SystemExit(f"RAUC bundle not found: {bundle}")
    if output == bundle:
        raise SystemExit("--output must not overwrite the RAUC bundle")
    validate_text("--channel", args.channel)
    validate_text("--compatible", args.compatible)
    validate_text("--version", args.version)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,159}", args.build_id):
        raise SystemExit("--build-id must be a non-empty build identifier (at most 160 characters)")

    bundle_url = args.bundle_url or bundle.name
    validate_text("--bundle-url", bundle_url)
    if args.notes_url is not None:
        validate_text("--notes-url", args.notes_url)

    manifest: dict[str, object] = {
        "schema": 1,
        "channel": args.channel,
        "profile": "sd-production" if os.environ.get("ARTEMIS_BUILD_PROFILE") == "sd-production" else "standard",
        "compatible": args.compatible,
        "version": args.version,
        "build_id": args.build_id,
        "released_at": released_at(args.released_at),
        "bundle": {
            "url": bundle_url,
            "sha256": sha256_file(bundle),
            "size": bundle.stat().st_size,
        },
        "source": {
            name: source_revision(repo_root, relative_path)
            for name, relative_path in SOURCE_REPOSITORIES.items()
        },
    }
    if args.notes_url is not None:
        manifest["notes_url"] = args.notes_url

    write_json_atomic(output, manifest)
    print(f"Generated release manifest: {output}")


if __name__ == "__main__":
    main()
