#!/usr/bin/env bash

log() {
  printf '[artemis-build] %s\n' "$*"
}

warn() {
  printf '[artemis-build] warning: %s\n' "$*" >&2
}

die() {
  printf '[artemis-build] error: %s\n' "$*" >&2
  exit 1
}

require_root() {
  [ "$(id -u)" -eq 0 ] || die "this command must run as root"
}

require_linux() {
  [ "$(uname -s)" = "Linux" ] || die "image builds require a Linux host with loop-device and ext4 support"
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "required command not found: $1"
}

script_dir() {
  cd "$(dirname "${BASH_SOURCE[1]}")" && pwd -P
}

repo_root_from_script() {
  local dir
  dir="$(script_dir)"
  cd "$dir/../.." && pwd -P
}

validate_user_name() {
  case "$1" in
    ''|*[!a-zA-Z0-9_-]*)
      die "invalid image user '$1'"
      ;;
  esac
}

validate_audio_codec_name() {
  case "$1" in
    ''|*[!a-z0-9_-]*)
      die "invalid audio codec '$1'"
      ;;
  esac
}

validate_display_type() {
  case "$1" in
    A|B) ;;
    *) die "invalid display type '$1'; expected A or B" ;;
  esac
}

clock_speed_to_mhz() {
  local speed="${1,,}"
  local whole fraction

  if [[ "$speed" =~ ^([1-9][0-9]*)(\.([0-9]{1,3}))?ghz$ ]]; then
    whole="${BASH_REMATCH[1]}"
    fraction="${BASH_REMATCH[3]:-}"
    fraction="${fraction}000"
    fraction="${fraction:0:3}"
    printf '%d\n' "$((10#$whole * 1000 + 10#$fraction))"
  elif [[ "$speed" =~ ^([1-9][0-9]*)mhz$ ]]; then
    printf '%d\n' "$((10#${BASH_REMATCH[1]}))"
  else
    return 1
  fi
}

validate_abs_path() {
  case "$1" in
    /*) ;;
    *) die "expected absolute path, got '$1'" ;;
  esac
}

partition_path() {
  local loop_dev="$1"
  local partition="$2"
  local path sysfs number device_number major minor expected actual node_dir

  for path in "${loop_dev}p${partition}" "${loop_dev}${partition}"; do
    sysfs="/sys/class/block/${path##*/}"
    # /dev can be missing or stale after a loop rescan, especially in a
    # chroot without udev. Only the kernel can identify the current partition.
    read -r number 2>/dev/null < "$sysfs/partition" || continue
    [ "$number" = "$partition" ] || continue
    read -r device_number 2>/dev/null < "$sysfs/dev" || continue
    [[ "$device_number" =~ ^([0-9]+):([0-9]+)$ ]] || continue
    major="${BASH_REMATCH[1]}"
    minor="${BASH_REMATCH[2]}"
    printf -v expected '%x:%x' "$major" "$minor"
    actual="$(stat -Lc '%t:%T' "$path" 2>/dev/null || true)"
    if [ -b "$path" ] && [ "$actual" = "$expected" ]; then
      printf '%s\n' "$path"
      return 0
    fi

    # Repair only loop partition nodes, using device numbers read from sysfs.
    # Never replace unrelated files or symlinks, or guess a device number.
    [[ "${loop_dev##*/}" =~ ^loop[0-9]+$ ]] || return 1
    [ "$(id -u)" -eq 0 ] || return 1
    [ ! -L "$path" ] || return 1
    if [ -e "$path" ] && ! [ -b "$path" ]; then
      return 1
    fi
    node_dir="$(mktemp -d "$(dirname "$path")/.artemis-loop-node.XXXXXX")" || return 1
    if ! mknod -m 0600 "$node_dir/node" b "$major" "$minor" ||
       ! mv -fT "$node_dir/node" "$path"; then
      rm -rf "$node_dir"
      return 1
    fi
    rmdir "$node_dir"
    printf '%s\n' "$path"
    return 0
  done
  return 1
}

wait_for_partitions() {
  local loop_dev="$1"
  shift
  local attempt partition missing

  # udevadm settle is a no-op in some build chroots. Wait for kernel metadata
  # and usable nodes as well, with a bounded failure if the scan never arrives.
  for ((attempt = 0; attempt < 50; attempt++)); do
    missing=""
    for partition in "$@"; do
      partition_path "$loop_dev" "$partition" >/dev/null 2>&1 || missing+=" $partition"
    done
    [ -n "$missing" ] || return 0
    sleep 0.1
  done
  warn "timed out waiting for partitions$missing on $loop_dev (check kernel partition metadata and /dev nodes)"
  return 1
}

partition_value() {
  local device="$1"
  local partition="$2"
  local unit="$3"
  local field="$4"

  parted -ms "$device" unit "$unit" print |
    awk -F: -v partition="$partition" -v field="$field" '$1 == partition {
      value = $field
      sub(/[A-Za-z]+$/, "", value)
      print value
      exit
    }'
}

partition_start_sector() {
  partition_value "$1" "$2" s 2
}

partition_end_sector() {
  partition_value "$1" "$2" s 3
}

partition_partuuid() {
  blkid -s PARTUUID -o value "$1"
}

find_partition_by_label() {
  local loop_dev="$1"
  local label="$2"
  local index path found_label

  for index in 1 2 3 4 5 6 7 8; do
    path="$(partition_path "$loop_dev" "$index" 2>/dev/null || true)"
    [ -n "$path" ] || continue
    found_label="$(blkid -s LABEL -o value "$path" 2>/dev/null || true)"
    if [ "$found_label" = "$label" ]; then
      printf '%s\n' "$path"
      return 0
    fi
  done

  return 1
}

kernel_release_candidates() {
  local root_dir="$1"
  local candidate

  [ -d "$root_dir/lib/modules" ] || return 0
  for candidate in "$root_dir"/lib/modules/*; do
    [ -d "$candidate" ] || continue
    basename "$candidate"
  done | sort -V
}

select_kernel_release() {
  local root_dir="$1"
  local requested="${2:-}"
  local release

  if [ -n "$requested" ]; then
    [ -d "$root_dir/lib/modules/$requested" ] || die "kernel release not found in image: $requested"
    printf '%s\n' "$requested"
    return 0
  fi

  if [ "${ARTEMIS_RT_KERNEL:-0}" = "1" ]; then
    release="$(kernel_release_candidates "$root_dir" | grep -E 'rpi-v8-rt($|[^[:alnum:]_])' | tail -n 1 || true)"
    [ -n "$release" ] || die "PREEMPT_RT kernel requested, but no rpi-v8-rt modules were found under $root_dir/lib/modules"
    printf '%s\n' "$release"
    return 0
  fi

  release="$(kernel_release_candidates "$root_dir" | grep -E 'rpi-2712($|[^[:alnum:]_])' | tail -n 1 || true)"
  if [ -z "$release" ]; then
    release="$(kernel_release_candidates "$root_dir" | tail -n 1 || true)"
  fi

  [ -n "$release" ] || die "no kernel modules found under $root_dir/lib/modules"
  printf '%s\n' "$release"
}
