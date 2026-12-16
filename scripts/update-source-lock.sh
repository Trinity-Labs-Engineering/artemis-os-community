#!/usr/bin/env bash
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
LOCK_FILE="$ROOT/build/config/source-lock.env"

usage() {
  cat <<'EOF'
Usage: scripts/update-source-lock.sh [--check]

Record the currently checked-out Artemis source graph in
build/config/source-lock.env. This command never fetches, pulls, or advances
a branch; update and review the desired submodules first, then run it and
commit the gitlinks and lock file together.

--check  Exit non-zero when the source lock differs, without changing it.
EOF
}

check_only=0
case "${1:-}" in
  '') ;;
  --check) check_only=1 ;;
  --help|-h) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

[ -f "$LOCK_FILE" ] || { printf '[artemis-build] source lock not found: %s\n' "$LOCK_FILE" >&2; exit 1; }

require_clean_checkout() {
  local path="$1" changes
  [ -e "$ROOT/$path/.git" ] || {
    printf '[artemis-build] source is not initialized: %s\n' "$path" >&2
    exit 1
  }
  changes="$(git -C "$ROOT/$path" status --porcelain --untracked-files=no --ignore-submodules=none)"
  [ -z "$changes" ] || {
    printf '[artemis-build] refusing to lock dirty source: %s\n' "$path" >&2
    exit 1
  }
}

source_commit() {
  git -C "$ROOT/$1" rev-parse HEAD
}

for source in \
  src/artemis-fw src/guitarix src/groovebox src/houston src/juce src/launchpad \
  src/midi-library \
  src/onscreen-keyboard src/groovebox/plugins/recorder8 \
  src/groovebox/plugins/sequencer8 src/groovebox/third_party/surge-xt
do
  require_clean_checkout "$source"
done

artemis_fw="$(source_commit src/artemis-fw)"
guitarix="$(source_commit src/guitarix)"
groovebox="$(source_commit src/groovebox)"
houston="$(source_commit src/houston)"
juce="$(source_commit src/juce)"
launchpad="$(source_commit src/launchpad)"
midi_library="$(source_commit src/midi-library)"
onscreen_keyboard="$(source_commit src/onscreen-keyboard)"
recorder8="$(source_commit src/groovebox/plugins/recorder8)"
sequencer8="$(source_commit src/groovebox/plugins/sequencer8)"
surge="$(source_commit src/groovebox/third_party/surge-xt)"

# Do not create a lock that cannot be reproduced from the Groovebox gitlinks.
for nested in \
  "plugins/recorder8:$recorder8" \
  "plugins/sequencer8:$sequencer8" \
  "third_party/surge-xt:$surge"
do
  path="${nested%%:*}"
  expected="${nested#*:}"
  recorded="$(git -C "$ROOT/src/groovebox" rev-parse "HEAD:$path")"
  [ "$recorded" = "$expected" ] || {
    printf '[artemis-build] Groovebox records %s at %s, but checkout is %s\n' \
      "$path" "$recorded" "$expected" >&2
    exit 1
  }
done

temporary_lock="$(mktemp "$ROOT/build/config/.source-lock.env.XXXXXX")"
cleanup() { rm -f "$temporary_lock"; }
trap cleanup EXIT

awk \
  -v artemis_fw="$artemis_fw" \
  -v guitarix="$guitarix" \
  -v groovebox="$groovebox" \
  -v houston="$houston" \
  -v juce="$juce" \
  -v launchpad="$launchpad" \
  -v midi_library="$midi_library" \
  -v onscreen_keyboard="$onscreen_keyboard" \
  -v recorder8="$recorder8" \
  -v sequencer8="$sequencer8" \
  -v surge="$surge" '
  /^ARTEMIS_LOCK_ARTEMIS_FW_COMMIT=/ { print "ARTEMIS_LOCK_ARTEMIS_FW_COMMIT=" artemis_fw; a=1; next }
  /^ARTEMIS_LOCK_GUITARIX_COMMIT=/ { print "ARTEMIS_LOCK_GUITARIX_COMMIT=" guitarix; b=1; next }
  /^ARTEMIS_LOCK_GROOVEBOX_COMMIT=/ { print "ARTEMIS_LOCK_GROOVEBOX_COMMIT=" groovebox; c=1; next }
  /^ARTEMIS_LOCK_HOUSTON_COMMIT=/ { print "ARTEMIS_LOCK_HOUSTON_COMMIT=" houston; d=1; next }
  /^ARTEMIS_LOCK_JUCE_COMMIT=/ { print "ARTEMIS_LOCK_JUCE_COMMIT=" juce; e=1; next }
  /^ARTEMIS_LOCK_LAUNCHPAD_COMMIT=/ { print "ARTEMIS_LOCK_LAUNCHPAD_COMMIT=" launchpad; f=1; next }
  /^ARTEMIS_LOCK_MIDI_LIBRARY_COMMIT=/ { print "ARTEMIS_LOCK_MIDI_LIBRARY_COMMIT=" midi_library; l=1; next }
  /^ARTEMIS_LOCK_ONSCREEN_KEYBOARD_COMMIT=/ { print "ARTEMIS_LOCK_ONSCREEN_KEYBOARD_COMMIT=" onscreen_keyboard; h=1; next }
  /^ARTEMIS_LOCK_RECORDER8_COMMIT=/ { print "ARTEMIS_LOCK_RECORDER8_COMMIT=" recorder8; i=1; next }
  /^ARTEMIS_LOCK_SEQUENCER8_COMMIT=/ { print "ARTEMIS_LOCK_SEQUENCER8_COMMIT=" sequencer8; j=1; next }
  /^ARTEMIS_LOCK_SURGE_COMMIT=/ { print "ARTEMIS_LOCK_SURGE_COMMIT=" surge; k=1; next }
  { print }
  END { if (!(a && b && c && d && e && f && h && i && j && k && l)) exit 1 }
' "$LOCK_FILE" > "$temporary_lock" || {
  printf '[artemis-build] source lock is missing a required commit entry\n' >&2
  exit 1
}

if cmp -s "$LOCK_FILE" "$temporary_lock"; then
  printf '[artemis-build] source lock already matches the checked-out source graph\n'
  exit 0
fi

if [ "$check_only" = 1 ]; then
  printf '[artemis-build] source lock differs from the checked-out source graph\n' >&2
  exit 1
fi

chmod --reference="$LOCK_FILE" "$temporary_lock"
mv -f "$temporary_lock" "$LOCK_FILE"
trap - EXIT
printf '[artemis-build] updated source lock from the checked-out source graph\n'
