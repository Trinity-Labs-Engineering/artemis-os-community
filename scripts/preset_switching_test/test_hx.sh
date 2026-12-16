#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# The Helix LT is wired to the same X18/XR18 MIDI and audio connections as the
# Artemis test.  CC 1/69 values 0-4 select the five snapshots under test; 7 is
# sent once before calibration to put the Helix in its initial test state.
MIDI_PORT="${MIDI_PORT:-X18/XR18}"
AUDIO_DEVICE="${AUDIO_DEVICE:-X18/XR18 Multichannel}"
MANIFEST="${MANIFEST:-$SCRIPT_DIR/helix_lt_manifest.json}"

cd "$SCRIPT_DIR"
exec python run_test.py run \
  --switching-mode helix-lt \
  --trigger mido \
  --midi-port "$MIDI_PORT" \
  --midi-channel 1 \
  --audio-device "$AUDIO_DEVICE" \
  --no-remote \
  --manifest "$MANIFEST" \
  "$@"
