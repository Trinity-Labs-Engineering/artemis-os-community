#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
MIDI_PORT="${MIDI_PORT:-X18/XR18}"
MIDI_CHANNEL="${MIDI_CHANNEL:-1}"
if [[ -z "${PYTHON:-}" ]]; then
  PYTHON="$SCRIPT_DIR/.venv/bin/python"
  if [[ ! -x "$PYTHON" ]]; then PYTHON=python3; fi
fi
cd "$SCRIPT_DIR"
# The tagged-return runner consumes the device's actual MIDI manifest.
# Keep the original gain-based experiment available explicitly.
if [[ "${RELAY_METHOD:-tones}" == tones ]]; then
  PORT_ARGS=()
  if [[ -n "${CAPTURE_PORTS:-}" ]]; then PORT_ARGS+=(--capture-ports "$CAPTURE_PORTS"); fi
  if [[ -n "${PLAYBACK_PORTS:-}" ]]; then PORT_ARGS+=(--playback-ports "$PLAYBACK_PORTS"); fi
  exec "$PYTHON" relay_tones.py --midi-port "$MIDI_PORT" --midi-channel "$MIDI_CHANNEL" "${PORT_ARGS[@]}" "$@"
fi
if [[ "$RELAY_METHOD" != gains ]]; then
  echo "RELAY_METHOD must be tones or gains" >&2
  exit 2
fi
CONTROL="${CONTROL:-$SCRIPT_DIR/relay_control.json}"
CAPTURE_PORTS="${CAPTURE_PORTS:-system:capture_2,system:capture_3,system:capture_4,system:capture_5,system:capture_6,system:capture_7,system:capture_8}"
PLAYBACK_PORTS="${PLAYBACK_PORTS:-system:playback_1,system:playback_2,system:playback_3,system:playback_4,system:playback_5,system:playback_6}"
exec "$PYTHON" relay_test.py run \
  --control "$CONTROL" \
  --midi-port "$MIDI_PORT" \
  --midi-channel "$MIDI_CHANNEL" \
  --capture-ports "$CAPTURE_PORTS" \
  --playback-ports "$PLAYBACK_PORTS" \
  "$@"
