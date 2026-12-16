#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
CONFIGURE_SPLASH="$REPO_ROOT/build/scripts/configure_splash.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-configure-splash-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
STUB_DIR="$WORK_DIR/bin"
CHROOT_LOG="$WORK_DIR/chroot.log"
mkdir -p "$ROOT_DIR/usr/bin" "$ROOT_DIR/usr/sbin" "$STUB_DIR"
: > "$ROOT_DIR/usr/bin/plymouth"
: > "$ROOT_DIR/usr/sbin/plymouth-set-default-theme"
: > "$ROOT_DIR/usr/sbin/update-initramfs"
chmod +x \
  "$ROOT_DIR/usr/bin/plymouth" \
  "$ROOT_DIR/usr/sbin/plymouth-set-default-theme" \
  "$ROOT_DIR/usr/sbin/update-initramfs"

cat > "$STUB_DIR/id" <<'EOF_ID'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF_ID
cat > "$STUB_DIR/chown" <<'EOF_CHOWN'
#!/usr/bin/env sh
exit 0
EOF_CHOWN
chmod +x "$STUB_DIR/id" "$STUB_DIR/chown"

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF_CHROOT'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
printf '%s\n' "$*" >> "${ARTEMIS_TEST_CHROOT_LOG:?}"
case "$1" in
  /usr/sbin/plymouth-set-default-theme)
    [ "$2" = "artemis" ]
    [ -f "$root_dir/usr/share/plymouth/themes/artemis/artemis.plymouth" ]
    [ -f "$root_dir/usr/share/plymouth/themes/artemis/artemis.script" ]
    [ -f "$root_dir/usr/share/plymouth/themes/artemis/splash_screen.png" ]
    ;;
  /usr/sbin/update-initramfs)
    [ "$2" = "-u" ]
    [ "$3" = "-k" ]
    [ "$4" = "all" ]
    ;;
  *) exit 1 ;;
esac
EOF_CHROOT
chmod +x "$CHROOT_STUB"

run_configure_splash() {
  PATH="$STUB_DIR:$PATH" \
    ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
    ARTEMIS_TEST_CHROOT_LOG="$CHROOT_LOG" \
    "$CONFIGURE_SPLASH" "$ROOT_DIR"
}

run_configure_splash
run_configure_splash

THEME_DIR="$ROOT_DIR/usr/share/plymouth/themes/artemis"
file "$REPO_ROOT/build/config/splash_screen.png" | grep -qF 'PNG image data, 720 x 1560,'
file "$REPO_ROOT/build/config/splash_screen_wayland.png" | grep -qF 'PNG image data, 1560 x 720,'
cmp "$REPO_ROOT/build/config/splash_screen.png" "$THEME_DIR/splash_screen.png"
cmp "$REPO_ROOT/build/config/splash_screen_wayland.png" "$ROOT_DIR/usr/share/artemis/splash_screen.png"
grep -qxF 'ModuleName=script' "$THEME_DIR/artemis.plymouth"
grep -qF 'Image("splash_screen.png")' "$THEME_DIR/artemis.script"
[ "$(stat -c '%a' "$THEME_DIR/splash_screen.png")" = "644" ]
[ "$(grep -cxF '/usr/sbin/plymouth-set-default-theme artemis' "$CHROOT_LOG")" -eq 2 ]
[ "$(grep -cxF '/usr/sbin/update-initramfs -u -k all' "$CHROOT_LOG")" -eq 2 ]

for runtime_script in \
  "$REPO_ROOT/build/rootfs/usr/local/bin/artemis_wayland_splash" \
  "$REPO_ROOT/build/rootfs/usr/local/sbin/artemis_prepare_wayland_splash" \
  "$REPO_ROOT/build/rootfs/usr/local/sbin/artemis_splash_handoff"
do
  bash -n "$runtime_script"
done
grep -qxF 'ConditionKernelCommandLine=splash' \
  "$REPO_ROOT/build/rootfs/etc/systemd/system/artemis-splash-handoff.service"
grep -qxF 'ExecStart=-/usr/bin/true' \
  "$REPO_ROOT/build/rootfs/etc/systemd/system/plymouth-quit.service.d/artemis-handoff.conf"
grep -qxF 'ExecStart=-/usr/bin/true' \
  "$REPO_ROOT/build/rootfs/etc/systemd/system/plymouth-quit-wait.service.d/artemis-handoff.conf"

printf 'configure_splash theme and initramfs tests passed\n'
