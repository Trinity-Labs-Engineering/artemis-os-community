#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_splash.sh ROOT_DIR

Installs the Artemis Plymouth theme and rebuilds every target initramfs so the
supplied splash is available as soon as kernel mode setting starts.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
SPLASH_IMAGE="${ARTEMIS_SPLASH_IMAGE:-$REPO_ROOT/build/config/splash_screen.png}"
WAYLAND_SPLASH_IMAGE="${ARTEMIS_WAYLAND_SPLASH_IMAGE:-$REPO_ROOT/build/config/splash_screen_wayland.png}"
THEME_SOURCE_DIR="${ARTEMIS_PLYMOUTH_THEME_DIR:-$REPO_ROOT/build/config/plymouth}"
THEME_DIR="$ROOT_DIR/usr/share/plymouth/themes/artemis"
WAYLAND_IMAGE_DIR="$ROOT_DIR/usr/share/artemis"

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -s "$SPLASH_IMAGE" ] || die "splash image not found or empty: $SPLASH_IMAGE"
[ -s "$WAYLAND_SPLASH_IMAGE" ] || die "Wayland splash image not found or empty: $WAYLAND_SPLASH_IMAGE"
[ -f "$THEME_SOURCE_DIR/artemis.plymouth" ] || die "Plymouth theme descriptor not found"
[ -f "$THEME_SOURCE_DIR/artemis.script" ] || die "Plymouth theme script not found"
[ -x "$ROOT_DIR/usr/bin/plymouth" ] || die "Plymouth is not installed in the image"
[ -x "$ROOT_DIR/usr/sbin/plymouth-set-default-theme" ] || die "plymouth-set-default-theme is not installed in the image"

install -d -m 0755 "$THEME_DIR" "$WAYLAND_IMAGE_DIR"
install -m 0644 "$THEME_SOURCE_DIR/artemis.plymouth" "$THEME_DIR/artemis.plymouth"
install -m 0644 "$THEME_SOURCE_DIR/artemis.script" "$THEME_DIR/artemis.script"
install -m 0644 "$SPLASH_IMAGE" "$THEME_DIR/splash_screen.png"
install -m 0644 "$WAYLAND_SPLASH_IMAGE" "$WAYLAND_IMAGE_DIR/splash_screen.png"
chown root:root \
  "$THEME_DIR" \
  "$THEME_DIR/artemis.plymouth" \
  "$THEME_DIR/artemis.script" \
  "$THEME_DIR/splash_screen.png" \
  "$WAYLAND_IMAGE_DIR" \
  "$WAYLAND_IMAGE_DIR/splash_screen.png"

"$CHROOT" "$ROOT_DIR" /usr/sbin/plymouth-set-default-theme artemis
"$CHROOT" "$ROOT_DIR" /usr/sbin/update-initramfs -u -k all

log "installed Artemis Plymouth theme and rebuilt target initramfs files"
