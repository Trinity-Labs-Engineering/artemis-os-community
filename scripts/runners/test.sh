#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ "${1:-}" == "qc" ]]; then
  shift
  exec python3 "$SCRIPT_DIR/../qc_testing/qc_runner.py" "$@"
fi
exec python3 "$SCRIPT_DIR/../testing/test_runner.py" "$@"
