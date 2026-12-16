#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$ROOT"

echo "Updating the parent branch from its upstream..."
git pull --ff-only --no-recurse-submodules
exec "$ROOT/scripts/bootstrap.sh"
