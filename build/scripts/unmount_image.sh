#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: unmount_image.sh MOUNT_DIR

Unmounts an image mounted by mount_image.sh and detaches its loop device.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_linux
require_root
require_cmd losetup
require_cmd mountpoint
require_cmd umount

MOUNT_DIR="$1"
ENV_FILE="$MOUNT_DIR/.artemis-mount.env"
[ -f "$ENV_FILE" ] || die "mount metadata not found: $ENV_FILE"

# shellcheck disable=SC1090
. "$ENV_FILE"

unmount_failures=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  if mountpoint -q "$path"; then
    if ! umount "$path"; then
      warn "normal unmount failed for $path; trying lazy unmount"
      if ! umount -l "$path"; then
        warn "could not unmount $path"
        unmount_failures=$((unmount_failures + 1))
      fi
    fi
  fi
done < <(
  awk -v mount_dir="$MOUNT_DIR" '
    $5 == mount_dir || index($5, mount_dir "/") == 1 {
      print length($5), $5
    }
  ' /proc/self/mountinfo |
    sort -rn |
    cut -d' ' -f2-
)

if losetup "$LOOP_DEV" >/dev/null 2>&1; then
  if ! losetup -d "$LOOP_DEV"; then
    warn "could not detach $LOOP_DEV"
    unmount_failures=$((unmount_failures + 1))
  fi
fi

if [ "$unmount_failures" -ne 0 ]; then
  die "$unmount_failures unmount operation(s) failed for $MOUNT_DIR"
fi

rm -f "$ENV_FILE"
log "unmounted $MOUNT_DIR and detached $LOOP_DEV"
