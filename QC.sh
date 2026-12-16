#!/usr/bin/env bash
set -euo pipefail
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [[ -n "${QC_PYTHON:-}" ]]; then
  PYTHON="$QC_PYTHON"
elif [[ -x "$ROOT/scripts/preset_switching_test/.venv/bin/python" ]]; then
  PYTHON="$ROOT/scripts/preset_switching_test/.venv/bin/python"
else
  PYTHON=python3
fi
if [[ "${1:-}" == "--prepare-manual" ]]; then
  shift
  exec "$PYTHON" "$ROOT/scripts/qc_testing/prepare_manual.py" "$@"
fi
exec "$PYTHON" "$ROOT/scripts/qc_testing/rolling_qc.py" "$@"
