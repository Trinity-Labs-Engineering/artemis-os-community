#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
UPDATER="$REPO_ROOT/scripts/update-source-lock.sh"

bash -n "$UPDATER"
test -x "$UPDATER"
grep -qF 'never fetches, pulls, or advances' "$UPDATER"
grep -qF 'ARTEMIS_LOCK_GROOVEBOX_COMMIT' "$UPDATER"
! grep -qF 'ARTEMIS_LOCK_BTMIDI_COMMIT' "$UPDATER"
grep -qF 'ARTEMIS_LOCK_JUCE_COMMIT' "$UPDATER"
grep -qF 'ARTEMIS_LOCK_MIDI_LIBRARY_COMMIT' "$UPDATER"
grep -qF 'ARTEMIS_LOCK_RECORDER8_COMMIT' "$UPDATER"
grep -qF 'ARTEMIS_LOCK_SEQUENCER8_COMMIT' "$UPDATER"
grep -qF 'ARTEMIS_LOCK_SURGE_COMMIT' "$UPDATER"
grep -qF 'rev-parse "HEAD:$path"' "$UPDATER"

printf 'source lock updater contract tests passed\n'
