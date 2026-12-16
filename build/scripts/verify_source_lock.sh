#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
DEFAULT_REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
REPO_ROOT="${1:-$DEFAULT_REPO_ROOT}"
LOCK_FILE="${2:-$REPO_ROOT/build/config/source-lock.env}"

fail() {
  printf '[artemis-build] source lock failed: %s\n' "$*" >&2
  exit 1
}

require_sha() {
  local name="$1"
  local value="$2"

  [ "${#value}" -eq 40 ] ||
    fail "$name must be a lowercase 40-character Git commit, got: $value"
  case "$value" in
    *[!0-9a-f]*) fail "$name must be a lowercase 40-character Git commit, got: $value" ;;
  esac
}

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    fail "sha256sum or shasum is required to verify source inputs"
  fi
}

verify_submodule() {
  local path="$1"
  local expected="$2"
  local gitlink
  local actual
  local changes

  require_sha "$path lock" "$expected"
  gitlink="$(git -C "$REPO_ROOT" ls-tree HEAD -- "$path" | awk '$1 == "160000" { print $3; exit }')"
  [ -n "$gitlink" ] || fail "$path is not a submodule in the outer commit"
  [ "$gitlink" = "$expected" ] ||
    fail "$path outer gitlink is $gitlink, but the source lock requires $expected"
  [ -e "$REPO_ROOT/$path/.git" ] ||
    fail "$path is not initialized; run scripts/bootstrap.sh"
  git -C "$REPO_ROOT/$path" rev-parse --is-inside-work-tree >/dev/null 2>&1 ||
    fail "$path is not initialized; run scripts/bootstrap.sh"
  actual="$(git -C "$REPO_ROOT/$path" rev-parse HEAD)"
  [ "$actual" = "$expected" ] ||
    fail "$path is checked out at $actual, expected $expected; run scripts/bootstrap.sh"
  changes="$(git -C "$REPO_ROOT/$path" status --porcelain --untracked-files=no --ignore-submodules=none)"
  [ -z "$changes" ] || fail "$path or one of its initialized submodules has tracked changes"
}

verify_gitlink() {
  local path="$1"
  local expected="$2"
  local gitlink

  require_sha "$path lock" "$expected"
  gitlink="$(git -C "$REPO_ROOT" ls-tree HEAD -- "$path" | awk '$1 == "160000" { print $3; exit }')"
  [ -n "$gitlink" ] || fail "$path is not a submodule in the outer commit"
  [ "$gitlink" = "$expected" ] ||
    fail "$path outer gitlink is $gitlink, but the source lock requires $expected"
}

verify_nested_submodules() {
  local path="$1"
  local nested_path
  local status_output
  local invalid
  local -a nested_paths=()

  [ -f "$REPO_ROOT/$path/.gitmodules" ] || return 0
  mapfile -t nested_paths < <(
    git -C "$REPO_ROOT/$path" config -f .gitmodules \
      --get-regexp '^submodule\..*\.path$' 2>/dev/null |
      sed 's/^[^ ]* //'
  )

  for nested_path in "${nested_paths[@]}"; do
    status_output="$(
      git -C "$REPO_ROOT/$path" submodule status --recursive -- "$nested_path"
    )" || fail "could not inspect nested submodule $path/$nested_path"
    invalid="$(printf '%s\n' "$status_output" | sed -n '/^[^ ]/p')"
    [ -z "$invalid" ] || {
      printf '%s\n' "$invalid" >&2
      fail "$path/$nested_path is missing, mismatched, or conflicted; run scripts/bootstrap.sh"
    }
  done
}

[ -d "$REPO_ROOT/.git" ] || fail "repository metadata not found at $REPO_ROOT"
[ -f "$LOCK_FILE" ] || fail "source lock not found: $LOCK_FILE"

# This is repository-controlled shell data containing assignments only.
# shellcheck disable=SC1090
. "$LOCK_FILE"

[ "${ARTEMIS_SOURCE_LOCK_FORMAT:-}" = 1 ] || fail "unsupported source lock format"

outer_changes="$(git -C "$REPO_ROOT" status --porcelain --untracked-files=no --ignore-submodules=all)"
[ -z "$outer_changes" ] || fail "outer repository has tracked changes; commit or stash them before building"

verify_submodule src/artemis-fw "$ARTEMIS_LOCK_ARTEMIS_FW_COMMIT"
# Regular image builds consume Guitarix only as a locked .deb plus checksum.
# Its outer gitlink still pins the source used by the separate package builder,
# but the image-build checkout intentionally need not materialize that source.
verify_gitlink src/guitarix "$ARTEMIS_LOCK_GUITARIX_COMMIT"
guitarix_verifier="$REPO_ROOT/build/scripts/verify_guitarix_source.sh"
[ -x "$guitarix_verifier" ] ||
  fail "Guitarix source verifier is missing or not executable: $guitarix_verifier"
if [ -f "$REPO_ROOT/src/guitarix/trunk/wscript" ]; then
  "$guitarix_verifier" \
    "$REPO_ROOT/src/guitarix" "$ARTEMIS_LOCK_GUITARIX_COMMIT" ||
    fail "materialized Guitarix source does not satisfy the locked source-native integration"
fi
verify_submodule src/groovebox "$ARTEMIS_LOCK_GROOVEBOX_COMMIT"
verify_submodule src/houston "$ARTEMIS_LOCK_HOUSTON_COMMIT"
verify_submodule src/juce "$ARTEMIS_LOCK_JUCE_COMMIT"
verify_submodule src/waveforms "$(git -C "$REPO_ROOT" ls-tree HEAD -- src/waveforms | awk '$1 == "160000" {print $3}')"
cpp_httplib_commit="$(git -C "$REPO_ROOT" ls-tree HEAD -- src/cpp-httplib | awk '$1 == "160000" { print $3; exit }')"
[ -n "$cpp_httplib_commit" ] || fail "src/cpp-httplib is not a submodule in the outer commit"
verify_submodule src/cpp-httplib "$cpp_httplib_commit"
verify_submodule src/launchpad "$ARTEMIS_LOCK_LAUNCHPAD_COMMIT"
verify_submodule src/midi-library "$ARTEMIS_LOCK_MIDI_LIBRARY_COMMIT"
verify_submodule src/onscreen-keyboard "$ARTEMIS_LOCK_ONSCREEN_KEYBOARD_COMMIT"
verify_nested_submodules src/groovebox
verify_nested_submodules src/houston
require_sha "labwc lock" "$ARTEMIS_LOCK_LABWC_COMMIT"

for nested_lock in \
  "plugins/recorder8:$ARTEMIS_LOCK_RECORDER8_COMMIT" \
  "plugins/sequencer8:$ARTEMIS_LOCK_SEQUENCER8_COMMIT" \
  "third_party/surge-xt:$ARTEMIS_LOCK_SURGE_COMMIT"
do
  nested_path="${nested_lock%%:*}"
  nested_expected="${nested_lock#*:}"
  require_sha "src/groovebox/$nested_path lock" "$nested_expected"
  nested_actual="$(git -C "$REPO_ROOT/src/groovebox" ls-tree HEAD -- "$nested_path" | awk '$1 == "160000" { print $3; exit }')"
  [ "$nested_actual" = "$nested_expected" ] ||
    fail "src/groovebox/$nested_path gitlink is $nested_actual, expected $nested_expected"
done

labwc_patch_path="$REPO_ROOT/build/patches/labwc/0001-artemis-disable-cursor-permanently.patch"
[ -f "$labwc_patch_path" ] || fail "labwc cursor policy patch is missing: $labwc_patch_path"
actual_labwc_patch_sha="$(sha256_file "$labwc_patch_path")"
[ "$actual_labwc_patch_sha" = "$ARTEMIS_LOCK_LABWC_PATCH_SHA256" ] ||
  fail "labwc cursor policy patch SHA-256 is $actual_labwc_patch_sha, expected $ARTEMIS_LOCK_LABWC_PATCH_SHA256"

# The development launchers can use tracked ARM64 executables directly.
for executable in "$REPO_ROOT/src/houston/plugins/meter/bin/houston_meter_service" \
    "$REPO_ROOT/src/houston/plugins/tuner/bin/houston_tuner_service" \
    "$REPO_ROOT/src/waveforms/spectrum/bin/Artemis Spectrum" \
    "$REPO_ROOT/src/waveforms/compressor/bin/Artemis Compressor" \
    "$REPO_ROOT/src/houston/plugins/recorder8/bin/recorder8"; do
  [ -x "$executable" ] && LC_ALL=C grep -aqE 'JUCE v7[.]0[.]12|juce_version_7_0_12' "$executable" ||
    fail "missing or obsolete JUCE development binary: $executable"
done

for required_path in \
  src/groovebox/main.sh \
  src/groovebox/plugins/recorder8/CMakeLists.txt \
  src/groovebox/plugins/sequencer8/CMakeLists.txt \
  src/groovebox/third_party/surge-xt/CMakeLists.txt \
  src/houston/plugins/meter/CMakeLists.txt \
  src/midi-library/data/all.json \
  src/midi-library/data/mapping.json
do
  [ -e "$REPO_ROOT/$required_path" ] ||
    fail "required source path is missing: $required_path; run scripts/bootstrap.sh"
done

[ -f "$REPO_ROOT/src/onscreen-keyboard/package.json" ] ||
  fail "shared on-screen keyboard package is missing; run scripts/bootstrap.sh"

printf '[artemis-build] source lock verified: Houston %.12s, Guitarix %.12s, Groovebox %.12s, OpenMIDI %.12s, JUCE %.12s, On-screen keyboard %.12s, Surge XT %.12s, labwc %.12s\n' \
  "$ARTEMIS_LOCK_HOUSTON_COMMIT" \
  "$ARTEMIS_LOCK_GUITARIX_COMMIT" \
  "$ARTEMIS_LOCK_GROOVEBOX_COMMIT" \
  "$ARTEMIS_LOCK_MIDI_LIBRARY_COMMIT" \
  "$ARTEMIS_LOCK_JUCE_COMMIT" \
  "$ARTEMIS_LOCK_ONSCREEN_KEYBOARD_COMMIT" \
  "$ARTEMIS_LOCK_SURGE_COMMIT" \
  "$ARTEMIS_LOCK_LABWC_COMMIT"
