#!/usr/bin/env bash
# Report the rootfs footprint of the installed Guitarix and SurgeXT.
#
# Measure package files and deployed program files, excluding shared dependencies.

set -uo pipefail

usage() {
    printf 'Usage: %s [ROOT_DIR]\n' "${0##*/}"
    printf 'Measure the installed rootfs footprint of Guitarix and SurgeXT.\n'
    printf 'ROOT_DIR defaults to / and may be a mounted image root.\n'
}

case ${1:-/} in
    -h|--help)
        usage
        exit 0
        ;;
esac

root_dir=${1:-/}
if [[ $# -gt 1 || ! -d $root_dir ]]; then
    usage >&2
    exit 2
fi
root_dir=$(cd "$root_dir" && pwd -P)
dpkg_dir="$root_dir/var/lib/dpkg"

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

package_is_installed() {
    [[ -d $dpkg_dir ]] || return 1
    dpkg-query --admindir="$dpkg_dir" -W -f='${db:Status-Status}' "$1" 2>/dev/null |
        grep -qx 'installed'
}

# st_blocks is in 512-byte units.  Tracking device/inode pairs prevents a
# hard-linked file, or a package file also named below, from being counted twice.
declare -A seen_inodes=()
program_blocks=0
program_files=0

add_path() {
    local image_path=$1 stat_line inode blocks

    [[ -e $image_path || -L $image_path ]] || return 0
    stat_line=$(stat -c '%d:%i:%b' -- "$image_path" 2>/dev/null) || return 0
    inode=${stat_line%:*}
    blocks=${stat_line##*:}

    [[ -n ${seen_inodes[$inode]+x} ]] && return 0
    seen_inodes[$inode]=1
    ((program_blocks += blocks))
    ((program_files += 1))
}

add_target_path() {
    local target_path=$1
    add_path "$root_dir$target_path"
}

add_target_tree() {
    local target_path=$1 image_path

    image_path="$root_dir$target_path"
    [[ -e $image_path || -L $image_path ]] || return 0
    while IFS= read -r -d '' image_path; do
        add_path "$image_path"
    done < <(find -P "$root_dir$target_path" -xdev -print0 2>/dev/null)
}

add_package() {
    local package=$1 package_path

    package_is_installed "$package" || return 1
    while IFS= read -r package_path; do
        [[ $package_path == /* ]] || continue
        add_target_path "$package_path"
    done < <(dpkg-query --admindir="$dpkg_dir" -L "$package" 2>/dev/null)
}

first_installed_package() {
    local package
    for package in "$@"; do
        if package_is_installed "$package"; then
            printf '%s\n' "$package"
            return 0
        fi
    done
    return 1
}

measure_program() {
    local name=$1 package_candidates=$2 extra_paths=$3 package

    seen_inodes=()
    program_blocks=0
    program_files=0

    # Only one package variant is selected: Artemis packages replace the
    # distribution variants, so counting both would inflate the total.
    read -r -a candidates <<< "$package_candidates"
    package=$(first_installed_package "${candidates[@]}" || true)
    if [[ -n $package ]]; then
        add_package "$package"
        source_desc="package: $package"
    else
        source_desc='deployed files only'
    fi

    read -r -a paths <<< "$extra_paths"
    local path
    for path in "${paths[@]}"; do
        # Deployment paths can be plugin bundles, so include their contents.
        # Package lists above use add_target_path instead: recursing into a
        # package-owned /usr or /etc directory would include unrelated files.
        add_target_tree "$path"
    done

    # Round physical 512-byte blocks up to the displayed KiB unit.
    program_kib=$(((program_blocks + 1) / 2))
    if ((program_files == 0)); then
        printf '%-22s %12s  %s\n' "$name" 'not installed' '-'
        return
    fi

    printf '%-22s %12s  %s; %d filesystem entries\n' \
        "$name" "$(format_kib "$program_kib")" "$source_desc" "$program_files"
    ((grand_blocks += program_blocks))
}

grand_blocks=0

printf 'Installed program footprint under %s\n' "$root_dir"
printf '(allocated disk blocks; excludes shared runtime dependencies and source/build trees)\n\n'
printf '%-22s %12s  %s\n' 'PROGRAM' 'FOOTPRINT' 'INCLUDED FILES'
printf '%-22s %12s  %s\n' '-------' '---------' '--------------'

measure_program \
    'Guitarix' \
    'artemis-guitarix guitarix' \
    '/etc/artemis/guitarix-source-version /etc/artemis/guitarix-package.sha256 /etc/artemis/artemis-guitarix@.service.in /etc/systemd/system/artemis-guitarix@.service /usr/local/bin/artemis_guitarix_server /usr/local/bin/artemis_guitarix_healthcheck /usr/local/bin/artemis_prepare_guitarix_state'
measure_program \
    'SurgeXT' \
    'artemis-surge-xt surge-xt' \
    '/etc/artemis/surge-source-version /etc/artemis/surge.env /etc/profile.d/artemis-groovebox-surge.sh /etc/environment.d/90-artemis-groovebox.conf'

grand_kib=$(((grand_blocks + 1) / 2))
printf '%-22s %12s\n' '-------' '---------'
printf '%-22s %12s\n' 'TOTAL' "$(format_kib "$grand_kib")"

if df_line=$(df -Pk "$root_dir" 2>/dev/null | awk 'NR == 2 { print $2, $3, $4 }'); then
    read -r filesystem_kib used_kib available_kib <<< "$df_line"
    if [[ -n ${filesystem_kib:-} ]]; then
        printf '\nFilesystem containing ROOT_DIR: %s total, %s used, %s available\n' \
            "$(format_kib "$filesystem_kib")" \
            "$(format_kib "$used_kib")" \
            "$(format_kib "$available_kib")"
    fi
fi
