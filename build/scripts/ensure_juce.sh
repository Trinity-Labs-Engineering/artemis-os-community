#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="${1:-$(cd "$SCRIPT_DIR/../.." && pwd -P)}"
EXPECTED_COMMIT="${2:-}"
JUCE_DIR="$REPO_ROOT/src/juce"

die() {
  printf '[artemis-build] JUCE setup failed: %s\n' "$*" >&2
  exit 1
}

if [ -z "$EXPECTED_COMMIT" ] && [ -f "$REPO_ROOT/build/config/source-lock.env" ]; then
  EXPECTED_COMMIT="$(sed -n 's/^ARTEMIS_LOCK_JUCE_COMMIT=//p' \
    "$REPO_ROOT/build/config/source-lock.env")"
fi
[ "${#EXPECTED_COMMIT}" -eq 40 ] ||
  die "expected commit must be a lowercase 40-character Git commit"
case "$EXPECTED_COMMIT" in
  *[!0-9a-f]*) die "expected commit must be a lowercase 40-character Git commit" ;;
esac

command -v git >/dev/null 2>&1 || die "git is required to install the pinned JUCE source checkout"
[ -d "$REPO_ROOT/.git" ] || die "repository metadata not found at $REPO_ROOT"

checkout_is_ready() {
  [ -f "$JUCE_DIR/CMakeLists.txt" ] &&
    git -C "$JUCE_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1 &&
    [ "$(git -C "$JUCE_DIR" rev-parse HEAD)" = "$EXPECTED_COMMIT" ]
}

if checkout_is_ready; then
  changes="$(git -C "$JUCE_DIR" status --porcelain --untracked-files=no)"
  [ -z "$changes" ] || die "src/juce has tracked changes"
  printf '[artemis-build] JUCE source ready: %.12s\n' "$EXPECTED_COMMIT"
  exit 0
fi

gitlink="$(git -C "$REPO_ROOT" ls-tree HEAD -- src/juce | awk '$1 == "160000" { print $3; exit }')"
[ "$gitlink" = "$EXPECTED_COMMIT" ] ||
  die "src/juce gitlink is ${gitlink:-missing}, expected $EXPECTED_COMMIT"

if ! checkout_is_ready; then
  if [ -e "$JUCE_DIR/.git" ]; then
    changes="$(git -C "$JUCE_DIR" status --porcelain --untracked-files=no 2>/dev/null || true)"
    [ -z "$changes" ] || die "src/juce has tracked changes; refusing to replace them"
  elif [ -e "$JUCE_DIR" ] && [ -n "$(find "$JUCE_DIR" ! -path "$JUCE_DIR" -print -quit 2>/dev/null)" ]; then
    die "src/juce exists but is not a JUCE Git checkout"
  fi

  printf '[artemis-build] installing pinned JUCE source at src/juce (%.12s)\n' "$EXPECTED_COMMIT"
  git -C "$REPO_ROOT" submodule sync -- src/juce
  git -C "$REPO_ROOT" submodule update --init --checkout -- src/juce ||
    die "could not initialise src/juce; check network access and retry"
fi

checkout_is_ready || die "src/juce was not checked out at $EXPECTED_COMMIT"
changes="$(git -C "$JUCE_DIR" status --porcelain --untracked-files=no)"
[ -z "$changes" ] || die "src/juce has tracked changes"

printf '[artemis-build] JUCE source ready: %.12s\n' "$EXPECTED_COMMIT"
