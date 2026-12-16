#!/usr/bin/env bash
if [[ -d /etc/artemis || -f /etc/rauc/system.conf ]]; then
  /usr/local/sbin/artemis-source-policy || exit 1
fi
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"
source "$ROOT/scripts/lib/device-git.sh"
artemis_git_transport

echo "Initialising Artemis OS source tree..."

# Initialise the locked top level first. The nested update below applies
# the scoped transport to the historical Guitarix dependency URL.
git submodule sync
artemis_submodule_git submodule update --init --jobs 8 -- \
  src/artemis-fw \
  src/cpp-httplib \
  src/guitarix \
  src/groovebox \
  src/houston \
  src/juce \
  src/launchpad \
  src/midi-library \
  src/onscreen-keyboard \
  src/waveforms

for repository in src/houston src/guitarix src/groovebox src/launchpad; do
  # Restrict recursive operations to registered modules.
  mapfile -t paths < <(git -C "$repository" config -f .gitmodules \
    --get-regexp '^submodule\..*\.path$' | cut -d' ' -f2-)
  (( ${#paths[@]} )) || continue
  git -C "$repository" submodule sync --recursive -- "${paths[@]}"

  artemis_submodule_git -C "$repository" submodule update --init --recursive --jobs 8 \
    --filter=blob:none -- "${paths[@]}"
done

# The pinned fork still advertises an obsolete NAM branch in .gitmodules.
# Override its hint locally, without advancing either gitlink.
git -C src/guitarix config submodule.trunk/src/NAM/NeuralAmpModelerCore.branch trinity-main

"$ROOT/build/scripts/verify_source_lock.sh" "$ROOT"

echo "Done."
