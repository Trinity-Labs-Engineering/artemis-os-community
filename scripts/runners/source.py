#!/usr/bin/env python3
"""Record the revisions in an Artemis checkout for offline comparison."""
import argparse
import csv
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRINITY = "Trinity Labs"
UPSTREAM = "Public upstream or fork"
# These Trinity-maintained forks also have public upstream histories.
PUBLIC_FORKS = {
    "src/guitarix",
    "src/guitarix/trunk/src/NAM/NeuralAmpModelerCore",
    "src/groovebox/third_party/surge-xt",
    "src/launchpad/appman/nnn",
}


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True,
                                   errors="surrogateescape", env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})


def module_urls(repo):
    if not (repo / ".gitmodules").is_file():
        return {}
    fields = {}
    for entry in git(repo, "config", "-z", "-f", ".gitmodules", "--list").split("\0"):
        key, _, value = entry.partition("\n")
        name, _, field = key.rpartition(".")
        if name.startswith("submodule.") and field in {"path", "url"}:
            fields.setdefault(name, {})[field] = value
    return {item["path"]: item.get("url", "") for item in fields.values() if "path" in item}


def group_for(path, url, parent_group):
    if path in PUBLIC_FORKS:
        return UPSTREAM
    if re.search(r"[:/]Trinity-Labs-Engineering/", url, re.IGNORECASE):
        return TRINITY
    if url.startswith(("./", "../")):
        return parent_group
    return UPSTREAM if url else "Unclassified gitlink"


def inventory(repo, group, name="artemis-os-community"):
    relative = repo.relative_to(ROOT).as_posix()
    branch = git(repo, "branch", "--show-current").rstrip("\n") or "DETACHED"
    yield group, name, relative, branch, git(repo, "rev-parse", "--verify", "HEAD").strip()[:7]

    urls = module_urls(repo)
    for entry in git(repo, "ls-files", "--stage", "-z").split("\0"):
        if not entry.startswith("160000 "):
            continue
        metadata, local = entry.split("\t", 1)
        _, pin, stage = metadata.split()
        if stage != "0":
            raise ValueError(f"Unresolved submodule at {repo / local}")
        child = repo / local
        path = child.relative_to(ROOT).as_posix()
        child_group = group_for(path, urls.get(local, ""), group)
        name = child.name
        if child_group == TRINITY and urls.get(local, "").removesuffix(".git").endswith("-community"):
            name = urls[local].rsplit("/", 1)[-1].removesuffix(".git")
        if (child / ".git").exists():
            yield from inventory(child, child_group, name)
        else:
            yield child_group, name, path, "NOT_CHECKED_OUT", pin[:7]


def main():
    parser = argparse.ArgumentParser(prog="./main.sh source", description=__doc__,
                                     epilog="Writes DOCS/FINGERPRINT.tsv. Detached checkouts use DETACHED. "
                                            "NOT_CHECKED_OUT rows give the parent index pin.")
    parser.parse_args()
    rows = sorted(inventory(ROOT, TRINITY), key=lambda row: (row[0] != TRINITY, row[0], row[2]))
    output = ROOT / "DOCS/FINGERPRINT.tsv"
    output.parent.mkdir(exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("group", "name", "path", "branch", "commit"))
            writer.writerows(rows)
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)
    print(f"Wrote DOCS/FINGERPRINT.tsv ({len(rows)} repositories and gitlinks).")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"source: {error}")
