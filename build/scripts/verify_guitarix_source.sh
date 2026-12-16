#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
GUITARIX_SOURCE="${1:-$REPO_ROOT/src/guitarix}"
EXPECTED_COMMIT="${2:-}"

fail() {
  printf '[artemis-build] Guitarix source contract failed: %s\n' "$*" >&2
  exit 1
}

[ -f "$GUITARIX_SOURCE/trunk/wscript" ] ||
  fail "source not found: $GUITARIX_SOURCE"
git -C "$GUITARIX_SOURCE" rev-parse --is-inside-work-tree >/dev/null 2>&1 ||
  fail "Git metadata not found at $GUITARIX_SOURCE"

actual_commit="$(git -C "$GUITARIX_SOURCE" rev-parse HEAD 2>/dev/null || true)"
[ -n "$actual_commit" ] || fail "could not determine source commit"
if [ -n "$EXPECTED_COMMIT" ] && [ "$actual_commit" != "$EXPECTED_COMMIT" ]; then
  fail "source commit $actual_commit does not match expected commit $EXPECTED_COMMIT"
fi

changes="$(git -C "$GUITARIX_SOURCE" status --porcelain --ignore-submodules=none 2>/dev/null)"
[ -z "$changes" ] || fail "source tree or one of its submodules has tracked changes"

invalid_submodules="$({
  git -C "$GUITARIX_SOURCE" submodule status --recursive 2>/dev/null || true
} | sed -n '/^[^ ]/p')"
[ -z "$invalid_submodules" ] || {
  printf '%s\n' "$invalid_submodules" >&2
  fail "source has missing, mismatched, or conflicted nested submodules"
}

for required_path in \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/calibration.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/calibration.h \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp \
  trunk/src/gx_head/engine/gx_internal_plugins.cpp \
  trunk/src/gx_head/engine/gx_neural_plugins.cpp \
  trunk/src/gx_head/engine/jsonrpc.cpp \
  trunk/src/headers/gx_neural_plugins.h
do
  [ -f "$GUITARIX_SOURCE/$required_path" ] ||
    fail "required integrated source path is missing: $required_path"
done

dsp_header="$GUITARIX_SOURCE/trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h"
a2_source="$GUITARIX_SOURCE/trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp"
neural_header="$GUITARIX_SOURCE/trunk/src/headers/gx_neural_plugins.h"
internal_source="$GUITARIX_SOURCE/trunk/src/gx_head/engine/gx_internal_plugins.cpp"
jsonrpc_source="$GUITARIX_SOURCE/trunk/src/gx_head/engine/jsonrpc.cpp"

grep -qF 'GetRuntimeDSPInfo' "$dsp_header" ||
  fail "NAM runtime identity is not integrated"
grep -qF 'static_cast<size_t>(num_frames) * Channels * sizeof(float)' "$a2_source" ||
  fail "bounded A2 current-block mirror is not integrated"
if grep -qF 'static_cast<size_t>(mbs) * Channels * sizeof(float)' "$a2_source"; then
  fail "A2 still mirrors the maximum block instead of the current block"
fi
grep -qF 'jw.write_key("namRuntime")' "$jsonrpc_source" ||
  fail "primary NAM runtime diagnostics are not integrated"
grep -qF 'jw.write_key("namRuntimes")' "$jsonrpc_source" ||
  fail "complete NAM runtime diagnostics are not integrated"
for rpc_method in jack_status jack_activate jack_deactivate; do
  grep -Fq "FUNCTION($rpc_method)" "$jsonrpc_source" ||
    fail "required RPC method is missing: $rpc_method"
done
grep -qF 'PluginDef::clear_state = clear_state_static;' "$internal_source" ||
  fail "smbPitchShift resident reset does not qualify the PluginDef callback slot"

awk '
  /^class NeuralAmp: public PluginDef/ { in_single = 1 }
  in_single && /runtime_status_generation = 0/ { found_single_state = 1 }
  in_single && /void publish_runtime_status/ { found_single_method = 1 }
  /^class NeuralAmpMulti: public PluginDef/ {
    in_single = 0
    in_multi = 1
  }
  in_multi && /runtime_status_generation_a = 0/ { found_multi_state = 1 }
  in_multi && /void publish_runtime_status/ { found_multi_method = 1 }
  /^class RtNeural: public PluginDef/ { in_multi = 0 }
  END {
    exit !(found_single_state && found_single_method &&
           found_multi_state && found_multi_method)
  }
' "$neural_header" ||
  fail "NAM runtime status state is not integrated into the correct host classes"

printf '[artemis-build] Guitarix source contract verified: %.12s (source-native NAM A2/runtime v1)\n' \
  "$actual_commit"
