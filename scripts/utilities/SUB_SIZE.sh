#!/usr/bin/env bash
# Print disk usage for each configured Git submodule.
#
# A submodule's .git entry is normally a small file pointing at the parent
# repository's .git/modules directory, so both locations need measuring.

set -uo pipefail

usage() {
    printf 'Usage: %s\n' "${0##*/}"
    printf 'Print worktree, Git-data, and combined disk usage for each submodule.\n'
}

if [[ ${1:-} == '--help' || ${1:-} == '-h' ]]; then
    usage
    exit 0
fi

repo_root=$(git rev-parse --show-toplevel 2>/dev/null) || {
    printf 'error: run this from inside a Git working tree\n' >&2
    exit 1
}

cd "$repo_root"

if [[ ! -f .gitmodules ]]; then
    printf 'No submodules are configured in %s\n' "$repo_root"
    exit 0
fi

format_kib() {
    awk -v kib="$1" 'BEGIN {
        split("KiB MiB GiB TiB PiB", units, " ")
        value = kib
        unit = 1
        while (value >= 1024 && unit < 5) {
            value /= 1024
            unit++
        }
        if (unit == 1)
            printf "%d %s", value, units[unit]
        else
            printf "%.1f %s", value, units[unit]
    }'
}

size_kib() {
    du -sk "$1" 2>/dev/null | awk 'NR == 1 { print $1 }'
}

git_directory() {
    local directory=$1 git_dir

    git_dir=$(git -C "$directory" rev-parse --git-dir 2>/dev/null) || return 1
    if [[ $git_dir != /* ]]; then
        git_dir=$(cd "$directory/$git_dir" 2>/dev/null && pwd -P) || return 1
    fi
    printf '%s\n' "$git_dir"
}

printf 'Submodule disk usage: %s\n\n' "$repo_root"
printf '%-34s %12s %12s %12s\n' 'SUBMODULE' 'WORKTREE' 'GIT DATA' 'TOTAL'
printf '%-34s %12s %12s %12s\n' '---------' '--------' '--------' '-----'

worktree_total=0
git_total=0
available=0
missing=0

# The NUL-delimited config output safely handles unusual submodule paths.
while IFS= read -r -d '' entry; do
    path=${entry#*$'\n'}

    # An uninitialised submodule can leave an empty directory behind.  Do not
    # let Git search upward from there and mistake the superproject for it.
    if [[ ! -d $path || ! -e $path/.git ]]; then
        printf '%-34s %12s %12s %12s\n' "$path" 'not initialized' '-' '-'
        ((missing += 1))
        continue
    fi

    worktree_kib=$(size_kib "$path")
    git_dir=$(git_directory "$path") || {
        printf '%-34s %12s %12s %12s\n' "$path" 'unavailable' 'unavailable' 'unavailable'
        ((missing += 1))
        continue
    }
    git_kib=$(size_kib "$git_dir")

    if [[ -z $worktree_kib || -z $git_kib ]]; then
        printf '%-34s %12s %12s %12s\n' "$path" 'unavailable' 'unavailable' 'unavailable'
        ((missing += 1))
        continue
    fi

    total_kib=$((worktree_kib + git_kib))
    printf '%-34s %12s %12s %12s\n' \
        "$path" "$(format_kib "$worktree_kib")" "$(format_kib "$git_kib")" "$(format_kib "$total_kib")"

    ((worktree_total += worktree_kib))
    ((git_total += git_kib))
    ((available += 1))
done < <(git config -z --file .gitmodules --get-regexp '^submodule\..*\.path$')

combined_total=$((worktree_total + git_total))
printf '%-34s %12s %12s %12s\n' '---------' '--------' '--------' '-----'
printf '%-34s %12s %12s %12s\n' \
    'TOTAL (checked out)' \
    "$(format_kib "$worktree_total")" \
    "$(format_kib "$git_total")" \
    "$(format_kib "$combined_total")"
printf '\nChecked out: %d; not available: %d\n' "$available" "$missing"
