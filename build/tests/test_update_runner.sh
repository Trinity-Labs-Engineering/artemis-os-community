#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
UPDATE_RUNNER="$REPO_ROOT/scripts/runners/update.sh"
WORK_DIR="$(mktemp -d /tmp/artemis-update-runner-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

bash -n "$UPDATE_RUNNER"
test -x "$UPDATE_RUNNER"

REMOTE="$WORK_DIR/remote.git"
WRITER="$WORK_DIR/writer"
FIXTURE="$WORK_DIR/artemis-os"
git init -q --bare "$REMOTE"
git clone -q "$REMOTE" "$WRITER"
git -C "$WRITER" config user.email test@artemis.invalid
git -C "$WRITER" config user.name 'Artemis Test'
printf 'initial\n' > "$WRITER/version.txt"
git -C "$WRITER" add version.txt
git -C "$WRITER" commit -q -m initial
git -C "$WRITER" push -q origin HEAD:main
git --git-dir="$REMOTE" symbolic-ref HEAD refs/heads/main

git init -q "$FIXTURE"
mkdir -p "$FIXTURE/src"
git clone -q "$REMOTE" "$FIXTURE/src/example-module"
git clone -q "$REMOTE" "$FIXTURE/src/juce"
pinned_juce_commit="$(git -C "$FIXTURE/src/juce" rev-parse HEAD)"
mkdir -p "$FIXTURE/scripts/runners"
cp "$UPDATE_RUNNER" "$FIXTURE/scripts/runners/"
cp "$REPO_ROOT/main.sh" "$FIXTURE/"
{
  printf '[submodule "src/example-module"]\n\tpath = src/example-module\n\turl = %s\n\tbranch = main\n' \
    "$REMOTE"
  printf '[submodule "src/juce"]\n\tpath = src/juce\n\turl = %s\n\tbranch = main\n' \
    "$REMOTE"
} > "$FIXTURE/.gitmodules"

printf 'local change\n' >> "$FIXTURE/src/example-module/version.txt"
printf 'untracked\n' > "$FIXTURE/src/example-module/local.txt"
printf 'remote change\n' > "$WRITER/remote.txt"
git -C "$WRITER" add remote.txt
git -C "$WRITER" commit -q -m update
git -C "$WRITER" push -q origin HEAD:main

output="$(cd "$FIXTURE" && ./main.sh update example-module 2>&1)"
grep -qF 'Local changes were stashed as' <<< "$output"
grep -qF 'Stashed local changes were restored.' <<< "$output"
test "$(git -C "$FIXTURE/src/example-module" rev-parse HEAD)" = "$(git -C "$WRITER" rev-parse HEAD)"
test "$(tail -n 1 "$FIXTURE/src/example-module/version.txt")" = 'local change'
test -f "$FIXTURE/src/example-module/local.txt"
test -z "$(git -C "$FIXTURE/src/example-module" stash list)"
test "$(git -C "$FIXTURE/src/juce" rev-parse HEAD)" = "$pinned_juce_commit"

if (cd "$FIXTURE" && ./main.sh update juce > "$WORK_DIR/juce.log" 2>&1); then
  printf 'update.sh unexpectedly accepted the pinned JUCE submodule\n' >&2
  exit 1
fi
grep -qF 'src/juce is pinned to JUCE 7.0.12' "$WORK_DIR/juce.log"

(cd "$FIXTURE" && ./main.sh update > "$WORK_DIR/all.log" 2>&1)
test "$(git -C "$FIXTURE/src/juce" rev-parse HEAD)" = "$pinned_juce_commit"

# A locally named branch follows the configured upstream branch.
git -C "$FIXTURE/src/example-module" branch -m local-device
(cd "$FIXTURE" && ./main.sh update example-module > "$WORK_DIR/upstream.log" 2>&1)
grep -qF 'Pulling origin/main' "$WORK_DIR/upstream.log"

# Bundle submodules are often pinned at a detached commit. In that state the
# configured .gitmodules branch supplies the pull target.
git -C "$FIXTURE/src/example-module" checkout -q --detach
printf 'detached update\n' > "$WRITER/detached.txt"
git -C "$WRITER" add detached.txt
git -C "$WRITER" commit -q -m detached-update
git -C "$WRITER" push -q origin HEAD:main
(cd "$FIXTURE" && ./main.sh update example-module > "$WORK_DIR/detached.log" 2>&1)
grep -qF 'Pulling origin/main' "$WORK_DIR/detached.log"
test "$(git -C "$FIXTURE/src/example-module" rev-parse HEAD)" = "$(git -C "$WRITER" rev-parse HEAD)"
test "$(tail -n 1 "$FIXTURE/src/example-module/version.txt")" = 'local change'

# A present directory without its own Git metadata must not be mistaken for
# the parent repository merely because it lives inside a work tree.
mkdir -p "$FIXTURE/src/missing-metadata"
printf '\n[submodule "src/missing-metadata"]\n\tpath = src/missing-metadata\n\turl = %s\n' \
  "$REMOTE" >> "$FIXTURE/.gitmodules"
if (cd "$FIXTURE" && ./main.sh update missing-metadata > "$WORK_DIR/missing.log" 2>&1); then
  printf 'update.sh unexpectedly accepted a submodule without Git metadata\n' >&2
  exit 1
fi
grep -qF 'Git metadata is not installed for this submodule' "$WORK_DIR/missing.log"

printf 'update runner tests passed\n'
