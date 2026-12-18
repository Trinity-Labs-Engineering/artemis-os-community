#!/usr/bin/env bash
set -euo pipefail

COMMUNITY=0
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ -e /usr/local/sbin/artemis-source-policy || -d /etc/artemis || -f /etc/rauc/system.conf ]]; then
  [[ "$(pwd -P)/scripts" == "$SCRIPT_DIR" ]] || exit 1
  /usr/local/sbin/artemis-source-policy --bootstrap || exit 1
  [[ "$(git rev-parse --show-toplevel)" == "$(pwd -P)" ]] || exit 1
  [[ "$(git rev-parse --absolute-git-dir)" == "$(pwd -P)/.git" ]] || exit 1
  COMMUNITY=1
fi
# shellcheck source=scripts/lib/device-assets.sh
source "$SCRIPT_DIR/lib/device-assets.sh"
# shellcheck source=scripts/lib/device-git.sh
source "$SCRIPT_DIR/lib/device-git.sh"

SOURCE_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source-only) SOURCE_ONLY=1 ;;
    --community) COMMUNITY=1 ;;
    -h|--help)
      printf 'Usage: %s [--source-only] [--community]\n\nInitialise pinned runtime sources with shallow, blob-filtered clones.\n--source-only skips firmware Python environment installation. No system build is run.\n--community checks Prod to Dev repository destinations before fetching.\n' "$0"
      exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
  esac
  shift
done

JOBS="${ARTEMIS_BOOTSTRAP_JOBS:-2}"
[[ "$JOBS" =~ ^[1-9][0-9]*$ ]] || { printf 'ARTEMIS_BOOTSTRAP_JOBS must be a positive integer\n' >&2; exit 2; }

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
if (( COMMUNITY )); then
  require_community_source . "$(git remote get-url origin)"
fi

excluded_modules=(
  guitarix
  surge-xt
  juce
  cpp-httplib
)

is_excluded() {
  local path="$1"
  local module

  for module in "${excluded_modules[@]}"; do
    if [[ "$path" == "$module" || "${path##*/}" == "$module" ]]; then
      return 0
    fi
  done
  return 1
}

echo "Initialising device source tree (excluding build-heavy submodules)..."

update_submodules() {
  local repo="$1"
  local key path url relative

  [[ -f "$repo/.gitmodules" ]] || return 0

  # Update one level at a time.  This is deliberately explicit instead of
  # using --recursive: nested repositories can use different submodule names
  # (for example third_party/surge-xt), which cannot be excluded reliably by
  # options prepared only from the root .gitmodules file.
  while read -r key path; do
    if is_excluded "$path"; then
      echo "Skipping $repo/$path"
      continue
    fi

    if (( COMMUNITY )); then
      relative="$repo/$path"
      relative="${relative#"$ROOT"/}"
      url="$(git -C "$repo" config -f .gitmodules --get "${key%.path}.url")"
      require_community_source "$relative" "$url"
      if [[ -e "$repo/$path/.git" ]]; then
        # A retry may find an existing checkout. Check it before any fetch.
        require_community_source "$relative" "$(git -C "$repo/$path" remote get-url origin)"
      fi
    fi

    # The device needs the pinned tree, not every historical binary/artwork
    # revision. Prevent a caller's recursive setting from bypassing exclusions.
    git -C "$repo" submodule sync -- "$path"
    artemis_submodule_git -c submodule.recurse=false -c fetch.recurseSubmodules=false \
      -C "$repo" submodule update --init --depth=1 --filter=blob:none \
      --jobs "$JOBS" -- "$path"
    configure_device_git "$repo/$path"
    if (( COMMUNITY )); then
      require_community_source "$relative" "$(git -C "$repo/$path" remote get-url origin)"
    fi
    if [[ "$path" == ui/src/assets/artemis-ui-assets ]]; then
      configure_device_assets "$repo/$path"
    fi
    update_submodules "$repo/$path"
  done < <(git -C "$repo" config --file .gitmodules --get-regexp '^submodule\..*\.path$' || true)
}

update_submodules "$ROOT"

firmware_init="$ROOT/src/artemis-fw/tools/init.sh"
if [[ "$SOURCE_ONLY" = 0 && -f "$firmware_init" ]]; then
  echo "Initialising Artemis firmware runtime dependencies..."
  ARTEMIS_SKIP_PIP_UPGRADE=1 bash "$firmware_init"
fi

echo "Done. Excluded: ${excluded_modules[*]}"
