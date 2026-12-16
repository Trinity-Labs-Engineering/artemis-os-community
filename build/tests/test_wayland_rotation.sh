#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
ROTATE="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_rotate_wayland"
HOTFIX="$REPO_ROOT/scripts/device/apply-display-rotation-hotfix.sh"
WORK_DIR="$(mktemp -d /tmp/artemis-wayland-rotation-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

STUB_DIR="$WORK_DIR/bin"
ROOT_DIR="$WORK_DIR/root"
CALL_LOG="$WORK_DIR/wlr-randr.log"
mkdir -p \
  "$STUB_DIR" \
  "$ROOT_DIR/etc/artemis" \
  "$ROOT_DIR/usr/local/bin" \
  "$ROOT_DIR/data/artemis/config/labwc" \
  "$ROOT_DIR/home/artemis/.config/labwc"

cat > "$STUB_DIR/wlr-randr" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${ARTEMIS_TEST_WLR_LOG:?}"
if [ "$#" -eq 0 ]; then
  printf 'DSI-1 "fixture"\n'
fi
EOF
chmod +x "$STUB_DIR/wlr-randr"

# Launchpad requires a 270-degree Wayland transform by default.
PATH="$STUB_DIR:$PATH" ARTEMIS_TEST_WLR_LOG="$CALL_LOG" "$ROTATE"
grep -qxF '' "$CALL_LOG"
grep -qxF -- '--output DSI-1 --transform 270' "$CALL_LOG"

: > "$CALL_LOG"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_TEST_WLR_LOG="$CALL_LOG" \
  ARTEMIS_WAYLAND_TRANSFORM=180 \
  "$ROTATE"
grep -qxF '' "$CALL_LOG"
grep -qxF -- '--output DSI-1 --transform 180' "$CALL_LOG"

cat > "$ROOT_DIR/etc/artemis/kiosk.env" <<'EOF'
ARTEMIS_HOME=/home/artemis
ARTEMIS_WAYLAND_TRANSFORM=270
LAUNCHPAD_WAYLAND_ROTATION=1
KEEP_ME=yes
EOF
for autostart in \
  "$ROOT_DIR/data/artemis/config/labwc/autostart" \
  "$ROOT_DIR/home/artemis/.config/labwc/autostart"; do
  cat > "$autostart" <<'EOF'
#!/usr/bin/env bash
/usr/local/bin/artemis_wayland_splash &
/usr/local/bin/artemis_rotate_wayland || true
/usr/local/bin/start_artemis_launchpad_wayland &
EOF
  chmod 0755 "$autostart"
done

run_hotfix() {
  ARTEMIS_TARGET_ROOT="$ROOT_DIR" ARTEMIS_RESTART_KIOSK=0 "$HOTFIX"
}
run_hotfix
run_hotfix

grep -qxF 'KEEP_ME=yes' "$ROOT_DIR/etc/artemis/kiosk.env"
grep -qxF 'LAUNCHPAD_WAYLAND_ROTATION=0' "$ROOT_DIR/etc/artemis/kiosk.env"
grep -qxF 'HOUSTON_WAYLAND_ROTATION=0' "$ROOT_DIR/etc/artemis/kiosk.env"
grep -qxF 'ARTEMIS_WAYLAND_TRANSFORM=270' "$ROOT_DIR/etc/artemis/kiosk.env"
test "$(grep -c '^LAUNCHPAD_WAYLAND_ROTATION=' "$ROOT_DIR/etc/artemis/kiosk.env")" -eq 1
test "$(grep -c '^HOUSTON_WAYLAND_ROTATION=' "$ROOT_DIR/etc/artemis/kiosk.env")" -eq 1
test "$(grep -c '^ARTEMIS_WAYLAND_TRANSFORM=' "$ROOT_DIR/etc/artemis/kiosk.env")" -eq 1
for autostart in \
  "$ROOT_DIR/data/artemis/config/labwc/autostart" \
  "$ROOT_DIR/home/artemis/.config/labwc/autostart"; do
  test "$(grep -c '^/usr/local/bin/artemis_rotate_wayland || true$' "$autostart")" -eq 1
  rotation_line="$(grep -nF '/usr/local/bin/artemis_rotate_wayland || true' "$autostart" | cut -d: -f1)"
  splash_line="$(grep -nF '/usr/local/bin/artemis_wayland_splash &' "$autostart" | cut -d: -f1)"
  test "$rotation_line" -lt "$splash_line"
done
cmp "$ROTATE" "$ROOT_DIR/usr/local/bin/artemis_rotate_wayland"
cmp "$REPO_ROOT/build/rootfs/usr/local/bin/start_artemis_launchpad_wayland" \
  "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland"
cmp "$REPO_ROOT/build/config/splash_screen_wayland.png" \
  "$ROOT_DIR/usr/share/artemis/splash_screen.png"

configure_script="$REPO_ROOT/build/scripts/configure_kiosk.sh"
rotation_line="$(grep -nF '/usr/local/bin/artemis_rotate_wayland || true' "$configure_script" | cut -d: -f1)"
splash_line="$(grep -nF '/usr/local/bin/artemis_wayland_splash &' "$configure_script" | cut -d: -f1)"
test "$rotation_line" -lt "$splash_line"

printf 'Wayland rotation tests passed\n'
