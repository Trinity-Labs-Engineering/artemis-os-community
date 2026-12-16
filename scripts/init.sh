#!/usr/bin/env bash
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)"
cd "$ROOT"

echo "Initialising Artemis OS checkout..."

# Sync local submodule URLs with .gitmodules.
git submodule sync --recursive

# bootstrap.sh handles the legacy unregistered gitlinks and initialises the
# nested dependencies used by Guitarix, Groovebox, and Houston.
exec "$ROOT/scripts/bootstrap.sh"
