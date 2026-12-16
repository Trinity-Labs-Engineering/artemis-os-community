#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# These selectors refer to the connected X18/XR18 interface.
MIDI_PORT="${MIDI_PORT:-X18/XR18}"
AUDIO_DEVICE="${AUDIO_DEVICE:-X18/XR18 Multichannel}"
ARTEMIS_HOST="${ARTEMIS_HOST:-dev@192.168.1.166}" # ARTEMIS_HOST="${ARTEMIS_HOST:-dev@192.168.1.21}"

if [[ -z "${PYTHON:-}" ]]; then
  PYTHON="$SCRIPT_DIR/.venv/bin/python"
  if [[ ! -x "$PYTHON" ]]; then PYTHON=python3; fi
fi

cd "$SCRIPT_DIR"
exec "$PYTHON" run_test.py run \
  --trigger mido \
  --midi-port "$MIDI_PORT" \
  --audio-device "$AUDIO_DEVICE" \
  --artemis-host "$ARTEMIS_HOST" \
  --target-profile release \
  --repeats 10 \
  --interval 0.5 \
  "$@"
