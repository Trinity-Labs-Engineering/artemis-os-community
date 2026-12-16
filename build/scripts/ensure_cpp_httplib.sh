#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="${1:-$(cd "$SCRIPT_DIR/../.." && pwd -P)}"
HTTPLIB_DIR="$REPO_ROOT/src/cpp-httplib"

die() {
  printf '[artemis-build] cpp-httplib setup failed: %s\n' "$*" >&2
  exit 1
}

command -v git >/dev/null 2>&1 || die "git is required"
[ -d "$REPO_ROOT/.git" ] || die "repository metadata not found at $REPO_ROOT"

EXPECTED_COMMIT="$(git -C "$REPO_ROOT" ls-tree HEAD -- src/cpp-httplib |
  awk '$1 == "160000" { print $3; exit }')"
[ "${#EXPECTED_COMMIT}" -eq 40 ] || die "src/cpp-httplib is not pinned by the current repository commit"

checkout_is_ready() {
  [ -f "$HTTPLIB_DIR/httplib.h" ] &&
    git -C "$HTTPLIB_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1 &&
    [ "$(git -C "$HTTPLIB_DIR" rev-parse HEAD)" = "$EXPECTED_COMMIT" ]
}

if ! checkout_is_ready; then
  if [ -e "$HTTPLIB_DIR/.git" ]; then
    changes="$(git -C "$HTTPLIB_DIR" status --porcelain --untracked-files=no 2>/dev/null || true)"
    [ -z "$changes" ] || die "src/cpp-httplib has tracked changes; refusing to replace them"
  elif [ -e "$HTTPLIB_DIR" ] && [ -n "$(find "$HTTPLIB_DIR" ! -path "$HTTPLIB_DIR" -print -quit 2>/dev/null)" ]; then
    die "src/cpp-httplib exists but is not a cpp-httplib Git checkout"
  fi

  printf '[artemis-build] installing pinned cpp-httplib source at src/cpp-httplib (%.12s)\n' "$EXPECTED_COMMIT"
  git -C "$REPO_ROOT" submodule sync -- src/cpp-httplib
  git -C "$REPO_ROOT" submodule update --init --checkout -- src/cpp-httplib ||
    die "could not initialise src/cpp-httplib; check network access and retry"
fi

checkout_is_ready || die "src/cpp-httplib was not checked out at $EXPECTED_COMMIT"
changes="$(git -C "$HTTPLIB_DIR" status --porcelain --untracked-files=no)"
[ -z "$changes" ] || die "src/cpp-httplib has tracked changes"
printf '[artemis-build] cpp-httplib source ready: %.12s\n' "$EXPECTED_COMMIT"
