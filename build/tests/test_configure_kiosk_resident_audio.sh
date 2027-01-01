#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
CONFIGURE_KIOSK="$REPO_ROOT/build/scripts/configure_kiosk.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-kiosk-resident-audio-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
PAYLOAD_REPO="$WORK_DIR/payload-repo"
STUB_DIR="$WORK_DIR/bin"
mkdir -p "$ROOT_DIR" "$PAYLOAD_REPO/build/rootfs" "$STUB_DIR"

# No image may require the obsolete privileged restart helper payload.
rsync -a \
  --exclude 'usr/local/sbin/artemis-audio-power' \
  "$REPO_ROOT/build/rootfs/" "$PAYLOAD_REPO/build/rootfs/"
test ! -e "$PAYLOAD_REPO/build/rootfs/usr/local/sbin/artemis-audio-power"

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env bash
if [ "${1:-}" = "-u" ]; then
  printf '0\n'
  exit 0
fi
exec /usr/bin/id "$@"
EOF

cat > "$STUB_DIR/chroot" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

cat > "$STUB_DIR/chown" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

for argument in "$@"; do
  case "$argument" in
    -*) continue ;;
    *:*) continue ;;
  esac
  if [ ! -e "$argument" ] && [ ! -L "$argument" ]; then
    printf 'chown target does not exist: %s\n' "$argument" >&2
    exit 1
  fi
done
EOF
chmod +x "$STUB_DIR/id" "$STUB_DIR/chroot" "$STUB_DIR/chown"

run_resident_audio_configuration() {
  local codec="$1" managed="$2"
  local nam_reference_level_dbu="${3:-12.0}"
  PATH="$STUB_DIR:$PATH" \
    ARTEMIS_REPO_ROOT="$PAYLOAD_REPO" \
    ARTEMIS_IMAGE_USER=dev \
    ARTEMIS_AUDIO_CODEC="$codec" \
    ARTEMIS_NAM_REFERENCE_LEVEL_DBU="$nam_reference_level_dbu" \
    ARTEMIS_ENABLE_KIOSK=0 \
    ARTEMIS_USB_TRANSFER_SIZE=0 \
    "$CONFIGURE_KIOSK" "$ROOT_DIR"

  python3 - "$ROOT_DIR" <<'PY'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
for directory in ("etc/chromium/policies/managed", "etc/opt/chrome/policies/managed"):
    policy = json.loads((root / directory / "artemis.json").read_text())
    assert policy["PasswordManagerEnabled"] is False
    assert policy["PromotionalTabsEnabled"] is False
    assert policy["PromotionsEnabled"] is False
PY

  test "$(readlink "$ROOT_DIR/etc/systemd/system/systemd-networkd-wait-online.service")" = /dev/null
  for audio_unit in artemis-jack.service artemis-guitarix@.service; do
    if grep -Eq '^Before=.*artemis-kiosk[.]service' "$ROOT_DIR/etc/systemd/system/$audio_unit"; then
      printf '%s must not delay kiosk startup\n' "$audio_unit" >&2
      exit 1
    fi
    grep -qxF 'TimeoutStartSec=15' "$ROOT_DIR/etc/systemd/system/$audio_unit"
  done
  test ! -e "$ROOT_DIR/usr/local/sbin/artemis-audio-power"
  test ! -e "$ROOT_DIR/etc/sudoers.d/030-artemis-audio-power"
  test -f "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart"
  test "$(stat -c '%a' "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart")" = "440"
  grep -qxF "dev ALL=(root) NOPASSWD: /usr/bin/systemctl restart artemis-kiosk.service" \
    "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart"
  test -x "$ROOT_DIR/usr/local/bin/artemis_power_button"
  test -f "$ROOT_DIR/etc/systemd/system/artemis-power-button.service"
  test -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-power-button.service"
  test "$(readlink "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-power-button.service")" = \
    "../artemis-power-button.service"
  grep -qxF 'ExecStart=/usr/local/bin/artemis_power_button --hold-seconds 3' \
    "$ROOT_DIR/etc/systemd/system/artemis-power-button.service"
  grep -qxF 'HandlePowerKey=ignore' \
    "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf"
  grep -qxF 'HandlePowerKeyLongPress=ignore' \
    "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf"
  grep -qxF "ExecStartPre=/usr/bin/labwc --artemis-no-cursor-check" \
    "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service"
  grep -qxF "ExecStart=/usr/bin/dbus-run-session -- /usr/bin/labwc --artemis-no-cursor" \
    "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service"
  grep -qxF "ARTEMIS_JACK_SERVICE_MANAGED=$managed" "$ROOT_DIR/etc/artemis/audio.env"
  grep -qxF "ARTEMIS_GUITARIX_SERVICE_MANAGED=$managed" "$ROOT_DIR/etc/artemis/audio.env"
  grep -qxF "ARTEMIS_NAM_REFERENCE_LEVEL_DBU=$nam_reference_level_dbu" "$ROOT_DIR/etc/artemis/audio.env"
  grep -qxF "ARTEMIS_WAYLAND_TRANSFORM=${ARTEMIS_WAYLAND_TRANSFORM:-270}" \
    "$ROOT_DIR/etc/artemis/kiosk.env"
  if [[ -n ${TONE3000_PUBLISHABLE_KEY:-} && $TONE3000_PUBLISHABLE_KEY != t3k_pub_LSCUAoPkui0TYJ6mBrA3Ji2dINDFFA-K ]]; then
    grep -qxF "TONE3000_PUBLISHABLE_KEY=$TONE3000_PUBLISHABLE_KEY" "$ROOT_DIR/etc/artemis/kiosk.env"
  else
    ! grep -q "^TONE3000_PUBLISHABLE_KEY=" "$ROOT_DIR/etc/artemis/kiosk.env" || return 1
  fi
  grep -qxF 'LAUNCHPAD_WAYLAND_ROTATION=0' "$ROOT_DIR/etc/artemis/kiosk.env"
  grep -qxF 'HOUSTON_WAYLAND_ROTATION=0' "$ROOT_DIR/etc/artemis/kiosk.env"
  grep -qxF 'HOUSTON_SUPPORT_SIGN_URL=https://artemis-support-upload.harry-688.workers.dev/sign' "$ROOT_DIR/etc/artemis/kiosk.env"
  autostart="$ROOT_DIR/home/dev/.config/labwc/autostart"
  rotation_line="$(grep -nF '/usr/local/bin/artemis_rotate_wayland || true' "$autostart" | cut -d: -f1)"
  splash_line="$(grep -nF '/usr/local/bin/artemis_wayland_splash &' "$autostart" | cut -d: -f1)"
  if [ -z "$rotation_line" ] || [ -z "$splash_line" ] || [ "$rotation_line" -ge "$splash_line" ]; then
    printf 'generated Labwc rotation does not precede splash painting\n' >&2
    exit 1
  fi
  grep -qxF "ExecCondition=/bin/sh -c 'test \"\$\$ARTEMIS_JACK_SERVICE_MANAGED\" = 1'" \
    "$ROOT_DIR/etc/systemd/system/artemis-jack.service"
  grep -qxF "ExecCondition=/bin/sh -c 'test \"\$\$ARTEMIS_GUITARIX_SERVICE_MANAGED\" = 1'" \
    "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service"
  if grep -Fq 'ExecCondition=/usr/bin/test ${ARTEMIS_' "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
    || grep -Fq 'ExecCondition=/usr/bin/test ${ARTEMIS_' "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service"; then
    printf 'generated audio service contains an unevaluated environment condition\n' >&2
    exit 1
  fi
}

run_resident_audio_configuration none 0
run_resident_audio_configuration cs4282p 1
run_resident_audio_configuration cs4282p 1
run_resident_audio_configuration cs4282p 1 18.0
TONE3000_PUBLISHABLE_KEY=t3k_pub_LSCUAoPkui0TYJ6mBrA3Ji2dINDFFA-K run_resident_audio_configuration cs4282p 1
ARTEMIS_WAYLAND_TRANSFORM=180 TONE3000_PUBLISHABLE_KEY=t3k_pub_test run_resident_audio_configuration cs4282p 1

printf 'configure_kiosk resident-audio idempotency tests passed\n'
