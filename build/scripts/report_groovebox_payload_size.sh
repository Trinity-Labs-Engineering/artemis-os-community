#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)}"
GROOVEBOX="$REPO_ROOT/src/groovebox"
SURGE="$GROOVEBOX/third_party/surge-xt"
GUITARIX="$REPO_ROOT/src/guitarix"
FREE_BUDGET_MIB="${ARTEMIS_DEVICE_FREE_BUDGET_MIB:-1228}"
SURGE_CAP_MIB="${ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB:-600}"

case "$FREE_BUDGET_MIB:$SURGE_CAP_MIB" in
  *[!0-9:]*|:*|*:) printf 'invalid payload size budget\n' >&2; exit 1 ;;
esac
[ -d "$GROOVEBOX" ] && [ -d "$SURGE/resources/data" ] || {
  printf 'Groovebox/SurgeXT sources are not initialised\n' >&2
  exit 1
}

# Match install_artemis.sh: retain Groovebox and its two plug-in worktrees, but
# omit generated files and the complete third_party tree.
source_bytes="$({
  find "$GROOVEBOX" \
    -path "$GROOVEBOX/third_party" -prune -o \
    -path '*/node_modules' -prune -o \
    -path '*/build' -prune -o \
    -path '*/build-*' -prune -o \
    -type f -printf '%s\n'
} | awk '{ total += $1 } END { print total + 0 }')"
surge_resources_bytes="$(du -sb "$SURGE/resources/data" | awk '{print $1}')"
surge_source_bytes="$(du -sb "$SURGE" | awk '{print $1}')"
guitarix_source_bytes=0
if [ -d "$GUITARIX" ]; then
  guitarix_source_bytes="$(du -sb "$GUITARIX" | awk '{print $1}')"
fi
surge_git_bytes=0
surge_git_dir="$REPO_ROOT/.git/modules/src/groovebox/modules/third_party/surge-xt"
if [ -d "$surge_git_dir" ]; then
  surge_git_bytes="$(du -sb "$surge_git_dir" | awk '{print $1}')"
fi
guitarix_git_bytes=0
guitarix_git_dir="$REPO_ROOT/.git/modules/src/guitarix"
if [ -d "$guitarix_git_dir" ]; then
  guitarix_git_bytes="$(du -sb "$guitarix_git_dir" | awk '{print $1}')"
fi

free_bytes=$((FREE_BUDGET_MIB * 1024 * 1024))
package_cap_bytes=$((SURGE_CAP_MIB * 1024 * 1024))
projected_bytes=$((source_bytes + package_cap_bytes))
excluded_source_bytes=$((surge_source_bytes + guitarix_source_bytes))
excluded_git_bytes=$((surge_git_bytes + guitarix_git_bytes))
reclaimed_bytes=$((excluded_source_bytes + excluded_git_bytes))

printf '[artemis-build] Groovebox payload sizing (no build performed):\n'
printf '  retained Groovebox/recorder8/sequencer8 source: %s bytes\n' "$source_bytes"
printf '  SurgeXT runtime data floor:                  %s bytes\n' "$surge_resources_bytes"
printf '  enforced SurgeXT installed-package ceiling:  %s MiB\n' "$SURGE_CAP_MIB"
printf '  excluded Guitarix/SurgeXT source:   %s bytes\n' "$excluded_source_bytes"
printf '  excluded nested Git metadata reclaimed:      %s bytes\n' "$excluded_git_bytes"
printf '  total development-image space reclaimed:     %s bytes\n' "$reclaimed_bytes"
printf '  device free-space budget:                    %s MiB\n' "$FREE_BUDGET_MIB"

[ "$surge_resources_bytes" -lt "$package_cap_bytes" ] || {
  printf 'SurgeXT resources alone exceed the configured package ceiling\n' >&2
  exit 1
}
[ "$projected_bytes" -le "$free_bytes" ] || {
  printf 'Groovebox plus the maximum accepted SurgeXT package exceeds the device budget\n' >&2
  exit 1
}
printf '  result: fits without relying on reclaimed metadata; at least %s bytes headroom\n' "$((free_bytes - projected_bytes))"
if [ "$reclaimed_bytes" -gt 0 ]; then
  printf '          old development images can additionally reclaim %s bytes\n' "$reclaimed_bytes"
fi
