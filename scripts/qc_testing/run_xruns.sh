#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
HOUSTON_DIR="$REPO_ROOT/src/houston"

cd "$HOUSTON_DIR"
exec python3 bin/performance_audit.py --release-gates "$@"
