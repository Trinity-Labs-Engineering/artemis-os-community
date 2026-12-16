#!/usr/bin/env bash
# Apply the required Wayland rotation before the splash is painted.
# Run on the target after pulling artemis-os:
#   sudo ./scripts/device/apply-display-rotation-hotfix.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
TARGET_ROOT="${ARTEMIS_TARGET_ROOT:-/}"
RESTART_KIOSK="${ARTEMIS_RESTART_KIOSK:-1}"

case "$TARGET_ROOT" in
  /) ;;
  /*) TARGET_ROOT="${TARGET_ROOT%/}" ;;
  *)
    printf 'ARTEMIS_TARGET_ROOT must be an absolute path: %s\n' "$TARGET_ROOT" >&2
    exit 2
    ;;
esac

if [ "$TARGET_ROOT" = / ] && [ "$(id -u)" -ne 0 ]; then
  printf 'Run this hotfix as root, for example: sudo %s\n' "$0" >&2
  exit 2
fi

for command in awk cmp install mktemp mv stat; do
  command -v "$command" >/dev/null 2>&1 || {
    printf 'Required command is unavailable: %s\n' "$command" >&2
    exit 2
  }
done

payload_bin="$REPO_ROOT/build/rootfs/usr/local/bin"
target_bin="$TARGET_ROOT/usr/local/bin"
target_share="$TARGET_ROOT/usr/share/artemis"
kiosk_env="$TARGET_ROOT/etc/artemis/kiosk.env"

[ -f "$kiosk_env" ] || {
  printf 'Artemis kiosk environment not found: %s\n' "$kiosk_env" >&2
  exit 2
}

install -d -m 0755 "$target_bin"
install -d -m 0755 "$target_share"
install -m 0755 "$payload_bin/artemis_rotate_wayland" "$target_bin/artemis_rotate_wayland"
install -m 0755 "$payload_bin/start_artemis_launchpad_wayland" "$target_bin/start_artemis_launchpad_wayland"
install -m 0644 "$REPO_ROOT/build/config/splash_screen_wayland.png" "$target_share/splash_screen.png"

rewrite_kiosk_env() {
  local source="$1" temporary
  temporary="$(mktemp "${source}.XXXXXX")"
  awk '
    /^ARTEMIS_WAYLAND_TRANSFORM=/ { next }
    /^LAUNCHPAD_WAYLAND_ROTATION=/ { next }
    /^HOUSTON_WAYLAND_ROTATION=/ { next }
    { print }
    END {
      print "ARTEMIS_WAYLAND_TRANSFORM=270"
      print "LAUNCHPAD_WAYLAND_ROTATION=0"
      print "HOUSTON_WAYLAND_ROTATION=0"
    }
  ' "$source" > "$temporary"
  install \
    -m "$(stat -c '%a' "$source")" \
    -o "$(stat -c '%u' "$source")" \
    -g "$(stat -c '%g' "$source")" \
    "$temporary" "$source"
  rm -f "$temporary"
}

repair_autostart_rotation() {
  local source="$1" temporary
  [ -f "$source" ] || return 0
  temporary="$(mktemp "${source}.XXXXXX")"
  awk '
    /^[[:space:]]*\/usr\/local\/bin\/artemis_rotate_wayland([[:space:]]|$)/ { next }
    NR == 1 && /^#!/ {
      print
      print "/usr/local/bin/artemis_rotate_wayland || true"
      inserted = 1
      next
    }
    NR == 1 {
      print "/usr/local/bin/artemis_rotate_wayland || true"
      inserted = 1
    }
    { print }
    END {
      if (!inserted) print "/usr/local/bin/artemis_rotate_wayland || true"
    }
  ' "$source" > "$temporary"
  if cmp -s "$temporary" "$source"; then
    rm -f "$temporary"
  else
    install \
      -m "$(stat -c '%a' "$source")" \
      -o "$(stat -c '%u' "$source")" \
      -g "$(stat -c '%g' "$source")" \
      "$temporary" "$source"
    rm -f "$temporary"
  fi
}

rewrite_kiosk_env "$kiosk_env"
repair_autostart_rotation "$TARGET_ROOT/data/artemis/config/labwc/autostart"
for autostart in "$TARGET_ROOT"/home/*/.config/labwc/autostart; do
  [ -e "$autostart" ] || continue
  repair_autostart_rotation "$autostart"
done

if [ "$TARGET_ROOT" = / ] && [ "$RESTART_KIOSK" = 1 ]; then
  command -v systemctl >/dev/null 2>&1 || {
    printf 'systemctl is unavailable; reboot to activate the display fix\n' >&2
    exit 2
  }
  systemctl restart artemis-kiosk.service
  printf 'Moved the required Wayland rotation before the splash and restarted the Artemis kiosk.\n'
else
  printf 'Moved the required Wayland rotation before the splash under %s.\n' "$TARGET_ROOT"
fi
