#!/usr/bin/env bash
if [[ -d /etc/artemis || -f /etc/rauc/system.conf ]]; then
  /usr/local/sbin/artemis-source-policy || exit 1
fi
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/../.." && pwd -P)"
GITMODULES="$SCRIPT_DIR/.gitmodules"
UPDATE_FAILED=0
TARGETED=0

usage() {
  cat <<'EOF'
Usage: ./main.sh update [module | --locked]

--locked pulls the parent checkout and installs its pinned sources.

Pull every initialized top-level submodule, or only the submodule whose path
ends with module (for example: ./main.sh update midi-library).

Local changes, including untracked files, are stashed before each pull and
restored afterwards. Submodules omitted from a device image are skipped. JUCE
is pinned to 7.0.12 for plugin compatibility and is never advanced by this tool.
A targeted launchpad update also rebuilds its UI. Restart Launchpad to load its new Python/UI code.
EOF
}

die() {
  printf 'update.sh: %s\n' "$*" >&2
  exit 2
}

if [[ "${1:-}" == "--locked" ]]; then
  [[ $# -eq 1 ]] || die "--locked takes no module argument"
  exec "$SCRIPT_DIR/scripts/runners/update-all.sh"
fi

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  usage
  exit 0
fi
[[ "$#" -le 1 ]] || die "expected at most one module suffix"
command -v git >/dev/null 2>&1 || die "Git is required"
[[ -f "$GITMODULES" ]] || die "no .gitmodules file found at $GITMODULES"

mapfile -t MODULE_PATHS < <(
  git config -f "$GITMODULES" --get-regexp '^submodule\..*\.path$' |
    while read -r _ path; do printf '%s\n' "$path"; done
)
[[ "${#MODULE_PATHS[@]}" -gt 0 ]] || die "no submodules are configured"

is_pinned_module() {
  [[ "$1" == src/juce ]]
}

if [[ "$#" -eq 1 ]]; then
  TARGETED=1
  suffix="${1%/}"
  suffix="${suffix#./}"
  matches=()
  for path in "${MODULE_PATHS[@]}"; do
    if [[ "$path" == "$suffix" || "$path" == */"$suffix" ]]; then
      matches+=("$path")
    fi
  done
  if [[ "${#matches[@]}" -eq 0 ]]; then
    die "no submodule path ends with '$suffix'"
  fi
  if [[ "${#matches[@]}" -gt 1 ]]; then
    printf 'update.sh: module suffix %q is ambiguous:\n' "$suffix" >&2
    printf '  %s\n' "${matches[@]}" >&2
    exit 2
  fi
  if is_pinned_module "${matches[0]}"; then
    die "${matches[0]} is pinned to JUCE 7.0.12 and cannot be updated by this tool"
  fi
  MODULE_PATHS=("${matches[0]}")
else
  updatable_paths=()
  for path in "${MODULE_PATHS[@]}"; do
    is_pinned_module "$path" || updatable_paths+=("$path")
  done
  MODULE_PATHS=("${updatable_paths[@]}")
fi

configured_branch() {
  local path="$1" key
  key="$(git config -f "$GITMODULES" --get-regexp '^submodule\..*\.path$' |
    awk -v wanted="$path" '$2 == wanted { sub(/\.path$/, ".branch", $1); print $1; exit }')"
  [[ -n "$key" ]] && git config -f "$GITMODULES" --get "$key" 2>/dev/null || true
}

update_module() {
  local path="$1" repo="$SCRIPT_DIR/$path" repo_root="" expected_root="" branch="" remote="origin" stash_ref="" stash_commit="" pull_status=0 restore_status=0

  if [[ ! -e "$repo" ]]; then
    if (( TARGETED != 0 )); then
      printf '\n[%s] Failed: this submodule is not installed in this build.\n' "$path" >&2
      return 1
    fi
    printf '\n[%s] Skipped: this submodule is not installed in this build.\n' "$path"
    return 0
  fi
  repo_root="$(git -C "$repo" rev-parse --show-toplevel 2>/dev/null || true)"
  expected_root="$(cd "$repo" 2>/dev/null && pwd -P || true)"
  if [[ -z "$repo_root" || "$repo_root" != "$expected_root" ]]; then
    printf '\n[%s] Failed: Git metadata is not installed for this submodule.\n' "$path" >&2
    printf '[%s] Use a Git-enabled Artemis build (ARTEMIS_ENABLE_GITHUB_SSH=1).\n' "$path" >&2
    return 1
  fi

  printf '\n[%s] Checking local changes...\n' "$path"
  if [[ -n "$(git -C "$repo" status --porcelain --untracked-files=all)" ]]; then
    if ! git -C "$repo" stash push --include-untracked \
      -m "artemis update.sh $(date -u +%Y-%m-%dT%H:%M:%SZ)"; then
      printf '[%s] Failed to stash local changes; pull was not attempted.\n' "$path" >&2
      return 1
    fi
    stash_commit="$(git -C "$repo" rev-parse --verify stash@{0})"
    stash_ref="stash@{0}"
    printf '[%s] Local changes were stashed as %s.\n' "$path" "${stash_commit:0:12}"
  else
    printf '[%s] Working tree is clean; no stash was needed.\n' "$path"
  fi

  branch="$(git -C "$repo" branch --show-current 2>/dev/null || true)"
  if [[ -n "$branch" ]]; then
    # An attached branch may track a differently named remote or branch.
    remote="$(git -C "$repo" config --get "branch.$branch.remote" || echo origin)"
    branch="$(git -C "$repo" config --get "branch.$branch.merge" || printf '%s' "$branch")"
    branch="${branch#refs/heads/}"
  else
    branch="$(configured_branch "$path")"
    if [[ "$branch" == "." ]]; then
      branch="$(git -C "$SCRIPT_DIR" branch --show-current)"
    fi
  fi
  if [[ -z "$branch" ]]; then
    branch="$(git -C "$repo" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
    branch="${branch#origin/}"
  fi
  if [[ -z "$branch" ]]; then
    printf '[%s] Failed: unable to determine the branch to pull.\n' "$path" >&2
    pull_status=1
  else
    printf '[%s] Pulling %s/%s with fast-forward-only safety...\n' "$path" "$remote" "$branch"
    if ! git -C "$repo" pull --ff-only --no-recurse-submodules "$remote" "$branch"; then
      printf '[%s] Pull failed. The submodule was not merged.\n' "$path" >&2
      pull_status=1
    fi
  fi

  if [[ -n "$stash_ref" ]]; then
    printf '[%s] Restoring stashed local changes...\n' "$path"
    if ! git -C "$repo" stash pop --index "$stash_ref"; then
      printf '[%s] Local changes could not be restored cleanly; the stash was kept.\n' "$path" >&2
      restore_status=1
    else
      printf '[%s] Stashed local changes were restored.\n' "$path"
    fi
  fi

  (( pull_status == 0 && restore_status == 0 ))
}

printf 'Updating %d Artemis submodule%s from %s...\n' \
  "${#MODULE_PATHS[@]}" "$([[ "${#MODULE_PATHS[@]}" -eq 1 ]] || printf 's')" "$SCRIPT_DIR"

for path in "${MODULE_PATHS[@]}"; do
  if ! update_module "$path"; then
    UPDATE_FAILED=1
  fi
done

if (( UPDATE_FAILED != 0 )); then
  printf '\nOne or more submodules could not be updated. Review the messages above.\n' >&2
  exit 1
fi

if (( TARGETED != 0 )) && [[ "${MODULE_PATHS[0]}" == src/launchpad ]]; then
  printf '\nRebuilding Launchpad UI...\n'
  "$SCRIPT_DIR/src/launchpad/bin/build.sh" || exit 1
fi
printf '\nSubmodule update complete.\n'
