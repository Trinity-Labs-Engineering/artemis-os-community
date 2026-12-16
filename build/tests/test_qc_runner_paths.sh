#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
QC_DIR="$REPO_ROOT/scripts/qc_testing"

bash -n "$QC_DIR"/*.sh

for runner in \
  "$QC_DIR/run_preset_switching_relay_coverage.sh" \
  "$QC_DIR/run_preset_switching_song.sh" \
  "$QC_DIR/run_xruns.sh"; do
  grep -qF 'REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"' "$runner"
done

grep -qF 'scripts/preset_switching_test/relay_test.sh' \
  "$QC_DIR/run_preset_switching_relay_coverage.sh"
grep -qF 'scripts/preset_switching_test/test.sh' \
  "$QC_DIR/run_preset_switching_song.sh"
grep -qF 'HOUSTON_DIR="$REPO_ROOT/src/houston"' "$QC_DIR/run_xruns.sh"

printf 'moved QC runner path contracts passed\n'
