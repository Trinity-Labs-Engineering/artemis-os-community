#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: mount_image.sh IMAGE MOUNT_DIR

Mounts a Raspberry Pi OS image at MOUNT_DIR/root and writes loop metadata to
MOUNT_DIR/.artemis-mount.env for unmount_image.sh.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 2 ] || { usage >&2; exit 2; }

require_linux
require_root
require_cmd losetup
require_cmd mount
require_cmd mountpoint
require_cmd blkid

IMAGE="$1"
MOUNT_DIR="$2"

[ -f "$IMAGE" ] || die "image not found: $IMAGE"
mkdir -p "$MOUNT_DIR/root"

LOOP_DEV="$(losetup --find --show --partscan "$IMAGE")"
cleanup_on_error() {
  if mountpoint -q "$MOUNT_DIR/root/data" 2>/dev/null; then
    umount "$MOUNT_DIR/root/data" >/dev/null 2>&1 || true
  fi
  if mountpoint -q "$MOUNT_DIR/root/boot/firmware" 2>/dev/null; then
    umount "$MOUNT_DIR/root/boot/firmware" >/dev/null 2>&1 || true
  fi
  if mountpoint -q "$MOUNT_DIR/selector" 2>/dev/null; then
    umount "$MOUNT_DIR/selector" >/dev/null 2>&1 || true
  fi
  if mountpoint -q "$MOUNT_DIR/root" 2>/dev/null; then
    umount "$MOUNT_DIR/root" >/dev/null 2>&1 || true
  fi
  losetup -d "$LOOP_DEV" >/dev/null 2>&1 || true
}
trap cleanup_on_error ERR EXIT

if command -v udevadm >/dev/null 2>&1; then
  udevadm settle
fi
wait_for_partitions "$LOOP_DEV" 1 2 || die "image partitions unavailable for $LOOP_DEV"

BOOTSEL_DEV=""
BOOT_DEV=""
BOOT_B_DEV=""
ROOT_DEV=""
ROOT_B_DEV=""
DATA_DEV="$(find_partition_by_label "$LOOP_DEV" ARTEMIS-DATA || true)"
AB_BOOT_LAYOUT=0
if partition_path "$LOOP_DEV" 5 >/dev/null 2>&1 &&
   partition_path "$LOOP_DEV" 6 >/dev/null 2>&1 &&
   partition_path "$LOOP_DEV" 7 >/dev/null 2>&1; then
  AB_BOOT_LAYOUT=1
  BOOTSEL_DEV="$(partition_path "$LOOP_DEV" 1)" || die "could not find selector partition for $LOOP_DEV"
  BOOT_DEV="$(partition_path "$LOOP_DEV" 2)" || die "could not find bootfs-a partition for $LOOP_DEV"
  BOOT_B_DEV="$(partition_path "$LOOP_DEV" 3)" || die "could not find bootfs-b partition for $LOOP_DEV"
  ROOT_DEV="$(partition_path "$LOOP_DEV" 5)" || die "could not find rootfs-a partition for $LOOP_DEV"
  ROOT_B_DEV="$(partition_path "$LOOP_DEV" 6)" || die "could not find rootfs-b partition for $LOOP_DEV"
  DATA_DEV="$(partition_path "$LOOP_DEV" 7)" || die "could not find data partition for $LOOP_DEV"
else
  BOOT_DEV="$(partition_path "$LOOP_DEV" 1)" || die "could not find boot partition for $LOOP_DEV"
  ROOT_DEV="$(partition_path "$LOOP_DEV" 2)" || die "could not find root partition for $LOOP_DEV"
  ROOT_B_DEV="$(find_partition_by_label "$LOOP_DEV" ARTEMIS-ROOT-B || true)"
  if [ -z "$DATA_DEV" ] && [ -z "$ROOT_B_DEV" ]; then
    DATA_DEV="$(partition_path "$LOOP_DEV" 3 || true)"
  fi
fi

mount "$ROOT_DEV" "$MOUNT_DIR/root"
mkdir -p "$MOUNT_DIR/root/boot/firmware"
mount "$BOOT_DEV" "$MOUNT_DIR/root/boot/firmware"
if [ -n "$BOOTSEL_DEV" ]; then
  mkdir -p "$MOUNT_DIR/selector"
  mount "$BOOTSEL_DEV" "$MOUNT_DIR/selector"
fi
if [ -n "$DATA_DEV" ]; then
  mkdir -p "$MOUNT_DIR/root/data"
  mount "$DATA_DEV" "$MOUNT_DIR/root/data"
fi

{
  printf 'LOOP_DEV=%q\n' "$LOOP_DEV"
  printf 'AB_BOOT_LAYOUT=%q\n' "$AB_BOOT_LAYOUT"
  printf 'BOOTSEL_DEV=%q\n' "$BOOTSEL_DEV"
  printf 'BOOT_DEV=%q\n' "$BOOT_DEV"
  printf 'BOOT_B_DEV=%q\n' "$BOOT_B_DEV"
  printf 'ROOT_DEV=%q\n' "$ROOT_DEV"
  printf 'ROOT_B_DEV=%q\n' "$ROOT_B_DEV"
  printf 'DATA_DEV=%q\n' "$DATA_DEV"
  printf 'MOUNT_DIR=%q\n' "$MOUNT_DIR"
  printf 'ROOT_DIR=%q\n' "$MOUNT_DIR/root"
  printf 'BOOT_DIR=%q\n' "$MOUNT_DIR/root/boot/firmware"
  printf 'SELECTOR_DIR=%q\n' "$MOUNT_DIR/selector"
  printf 'DATA_DIR=%q\n' "$MOUNT_DIR/root/data"
} > "$MOUNT_DIR/.artemis-mount.env"

trap - ERR EXIT
log "mounted $IMAGE at $MOUNT_DIR/root using $LOOP_DEV"
