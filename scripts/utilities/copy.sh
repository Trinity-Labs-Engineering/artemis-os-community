#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source "$repo_root/scripts/lib/build-profile.sh"
bundle="$repo_root/build/output/$ARTEMIS_BUNDLE_NAME"
mount_dir="${ARTEMIS_USB_MOUNT:-}"
device="${ARTEMIS_USB_DEVICE:-}"
if [[ -n "$mount_dir" && -n "$device" || -z "$mount_dir" && -z "$device" ]]; then
  echo 'Set ARTEMIS_USB_MOUNT to a mounted volume or ARTEMIS_USB_DEVICE to a block device.' >&2
  exit 2
fi
[[ -f "$bundle" ]] || { echo "Bundle missing: $bundle" >&2; exit 1; }

privilege=()
temporary=''
owned_mount=''
cleanup() {
  if [[ -n "$temporary" ]]; then "${privilege[@]}" rm -f -- "$temporary"; fi
  if [[ -n "$owned_mount" ]]; then
    if mountpoint -q -- "$owned_mount"; then sudo umount -- "$owned_mount"; fi
    rmdir -- "$owned_mount"
  fi
}
trap cleanup EXIT
if [[ -n "$device" ]]; then
  [[ -b "$device" ]] || { echo "Expected a block device at $device" >&2; exit 1; }
  owned_mount="$(mktemp -d)"
  mount_dir="$owned_mount"
  sudo mount -- "$device" "$mount_dir"
  privilege=(sudo)
fi
mountpoint -q -- "$mount_dir" || { echo "Expected a mounted volume at $mount_dir" >&2; exit 1; }
"${privilege[@]}" mkdir -p -- "$mount_dir/Updates"
temporary="$("${privilege[@]}" mktemp -- "$mount_dir/Updates/.artemis-transfer.XXXXXXXX")"
"${privilege[@]}" cp -- "$bundle" "$temporary"
"${privilege[@]}" sync -f "$temporary"
"${privilege[@]}" mv -fT -- "$temporary" "$mount_dir/Updates/$ARTEMIS_BUNDLE_NAME"
temporary=''
"${privilege[@]}" sync -f "$mount_dir"
