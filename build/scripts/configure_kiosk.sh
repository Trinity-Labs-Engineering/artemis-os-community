#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_kiosk.sh ROOT_DIR

Installs the Wayland kiosk scripts and systemd unit into a mounted image.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root
require_cmd rsync

ROOT_DIR="$1"
CHROOT="$SCRIPT_DIR/chroot_exec.sh"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
PAYLOAD_ROOT="$REPO_ROOT/build/rootfs"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_HOME="/home/$IMAGE_USER"
ENABLE_KIOSK="${ARTEMIS_ENABLE_KIOSK:-1}"
WAYLAND_TRANSFORM="${ARTEMIS_WAYLAND_TRANSFORM:-270}"
AUDIO_CODEC="${ARTEMIS_AUDIO_CODEC:-cs4282p}"
AUDIO_IRQ_AUDIT_PATTERN="${ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN:-}"
RT_KERNEL="${ARTEMIS_RT_KERNEL:-0}"
JACK_PROFILE="${ARTEMIS_JACK_PROFILE:-32/2}"
NAM_COMPUTE_PROFILE="${ARTEMIS_NAM_COMPUTE_PROFILE:-a2-full}"
NAM_REFERENCE_LEVEL_DBU="${ARTEMIS_NAM_REFERENCE_LEVEL_DBU:-12.0}"
ARTEMIS_DATA_ROOT="${ARTEMIS_DATA_ROOT:-/data/artemis}"
USB_TRANSFER_SIZE="${ARTEMIS_USB_TRANSFER_SIZE-2G}"
DATA_ENABLED=0
JACK_SERVICE_MANAGED=1
case "$JACK_PROFILE" in
  32/2) JACK_FRAMES_PER_PERIOD=32; JACK_PERIODS=2 ;;
  64/2) JACK_FRAMES_PER_PERIOD=64; JACK_PERIODS=2 ;;
  128/2) JACK_FRAMES_PER_PERIOD=128; JACK_PERIODS=2 ;;
  128/3) JACK_FRAMES_PER_PERIOD=128; JACK_PERIODS=3 ;;
  256/2) JACK_FRAMES_PER_PERIOD=256; JACK_PERIODS=2 ;;
  *) die "ARTEMIS_JACK_PROFILE must be 32/2, 64/2, 128/2, 128/3, or 256/2" ;;
esac

# Do not install a retired default inherited from an older build environment.
if [[ ${TONE3000_PUBLISHABLE_KEY:-} == t3k_pub_LSCUAoPkui0TYJ6mBrA3Ji2dINDFFA-K ]]; then
  unset TONE3000_PUBLISHABLE_KEY
fi
if [[ -n ${TONE3000_PUBLISHABLE_KEY:-} && ! $TONE3000_PUBLISHABLE_KEY =~ ^t3k_pub_[A-Za-z0-9_-]+$ ]]; then
  die "Houston requires a TONE3000 publishable application key (t3k_pub_…)."
fi

validate_user_name "$IMAGE_USER"
validate_audio_codec_name "$AUDIO_CODEC"
[ "${#AUDIO_IRQ_AUDIT_PATTERN}" -le 256 ] ||
  die "ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN must be at most 256 characters"
case "$AUDIO_IRQ_AUDIT_PATTERN" in
  *[[:space:]\'\"\\]*)
    die "ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN cannot contain whitespace, quotes, or backslashes"
    ;;
esac
case "$RT_KERNEL" in
  0|1) ;;
  *) die "ARTEMIS_RT_KERNEL must be 0 or 1" ;;
esac
case "$NAM_COMPUTE_PROFILE" in
  a2-lite|a2-full) ;;
  a2-standard) NAM_COMPUTE_PROFILE=a2-full ;;
  *) die "ARTEMIS_NAM_COMPUTE_PROFILE must be a2-lite or a2-full" ;;
esac
if [[ ! "$NAM_REFERENCE_LEVEL_DBU" =~ ^-?[0-9]+([.][0-9]+)?$ ]] ||
   ! awk -v value="$NAM_REFERENCE_LEVEL_DBU" 'BEGIN { exit !(value >= -60.0 && value <= 60.0) }'; then
  die "ARTEMIS_NAM_REFERENCE_LEVEL_DBU must be a finite number from -60 to 60"
fi
if [ "$AUDIO_CODEC" = "none" ]; then
  JACK_SERVICE_MANAGED=0
fi
validate_abs_path "$ARTEMIS_DATA_ROOT"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -d "$PAYLOAD_ROOT" ] || die "rootfs payload not found: $PAYLOAD_ROOT"
if command -v mountpoint >/dev/null 2>&1 && mountpoint -q "$ROOT_DIR/data"; then
  DATA_ENABLED=1
fi
if [ "$DATA_ENABLED" != "1" ] && [ "${ARTEMIS_REQUIRE_DATA_PARTITION:-0}" = "1" ]; then
  die "data partition is required, but $ROOT_DIR/data is not mounted"
fi
USB_TRANSFER_ENABLED=0
if [ "$DATA_ENABLED" = "1" ] && [ -n "$USB_TRANSFER_SIZE" ] && [ "$USB_TRANSFER_SIZE" != "0" ]; then
  USB_TRANSFER_ENABLED=1
fi

log "installing kiosk payload"
rsync -a --no-owner --no-group --no-perms "$PAYLOAD_ROOT/" "$ROOT_DIR/"
# Google Chrome uses a separate policy directory when selected as a fallback.
install -D -m 0644 "$PAYLOAD_ROOT/etc/chromium/policies/managed/artemis.json" \
  "$ROOT_DIR/etc/opt/chrome/policies/managed/artemis.json"
chown root:root \
  "$ROOT_DIR/etc" \
  "$ROOT_DIR/etc/artemis" \
  "$ROOT_DIR/etc/artemis/artemis-kiosk.service.in" \
  "$ROOT_DIR/etc/artemis/artemis-jack.service.in" \
  "$ROOT_DIR/etc/artemis/artemis-guitarix@.service.in" \
  "$ROOT_DIR/etc/systemd/logind.conf.d" \
  "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf" \
  "$ROOT_DIR/etc/systemd/system/artemis-audio-codec-init.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-audio-buffer.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-kiosk-recovery.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-power-button.service" \
  "$ROOT_DIR/usr" \
  "$ROOT_DIR/usr/local" \
  "$ROOT_DIR/usr/local/bin" \
  "$ROOT_DIR/usr/local/sbin" \
  "$ROOT_DIR/usr/local/bin/artemis_configure_audio_codec" \
  "$ROOT_DIR/usr/local/bin/artemis_audit_audio_irq" \
  "$ROOT_DIR/usr/local/bin/artemis_jack_server" \
  "$ROOT_DIR/usr/local/bin/artemis_prepare_audio_buffer" \
  "$ROOT_DIR/usr/local/bin/artemis_jack_healthcheck" \
  "$ROOT_DIR/usr/local/bin/artemis_set_performance_governor" \
  "$ROOT_DIR/usr/local/bin/artemis_guitarix_server" \
  "$ROOT_DIR/usr/local/bin/artemis_guitarix_healthcheck" \
  "$ROOT_DIR/usr/local/bin/artemis_prepare_guitarix_state" \
  "$ROOT_DIR/usr/local/bin/artemis_rotate_wayland" \
  "$ROOT_DIR/usr/local/bin/artemis_configure_labwc_touch" \
  "$ROOT_DIR/usr/local/bin/artemis_wayland_splash" \
  "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" \
  "$ROOT_DIR/usr/local/bin/artemis_profile_persistence" \
  "$ROOT_DIR/usr/local/bin/artemis_power_button" \
  "$ROOT_DIR/usr/local/sbin/artemis_prepare_wayland_splash" \
  "$ROOT_DIR/usr/local/sbin/artemis_splash_handoff" \
  "$ROOT_DIR/etc/systemd/system/artemis-splash-handoff.service" \
  "$ROOT_DIR/etc/systemd/system/plymouth-quit.service.d/artemis-handoff.conf" \
  "$ROOT_DIR/etc/systemd/system/plymouth-quit-wait.service.d/artemis-handoff.conf"
chmod 0755 \
  "$ROOT_DIR/etc" \
  "$ROOT_DIR/etc/artemis" \
  "$ROOT_DIR/usr" \
  "$ROOT_DIR/usr/local" \
  "$ROOT_DIR/usr/local/bin" \
  "$ROOT_DIR/usr/local/sbin"
chmod 0644 \
  "$ROOT_DIR/etc/artemis/artemis-kiosk.service.in" \
  "$ROOT_DIR/etc/artemis/artemis-jack.service.in" \
  "$ROOT_DIR/etc/artemis/artemis-guitarix@.service.in"
chmod 0644 \
  "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf" \
  "$ROOT_DIR/etc/systemd/system/artemis-audio-codec-init.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-audio-buffer.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-kiosk-recovery.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-power-button.service"
chmod 0755 \
  "$ROOT_DIR/usr/local/bin/artemis_configure_audio_codec" \
  "$ROOT_DIR/usr/local/bin/artemis_audit_audio_irq" \
  "$ROOT_DIR/usr/local/bin/artemis_jack_server" \
  "$ROOT_DIR/usr/local/bin/artemis_prepare_audio_buffer" \
  "$ROOT_DIR/usr/local/bin/artemis_jack_healthcheck" \
  "$ROOT_DIR/usr/local/bin/artemis_set_performance_governor" \
  "$ROOT_DIR/usr/local/bin/artemis_guitarix_server" \
  "$ROOT_DIR/usr/local/bin/artemis_guitarix_healthcheck" \
  "$ROOT_DIR/usr/local/bin/artemis_prepare_guitarix_state" \
  "$ROOT_DIR/usr/local/bin/artemis_rotate_wayland" \
  "$ROOT_DIR/usr/local/bin/artemis_configure_labwc_touch" \
  "$ROOT_DIR/usr/local/bin/artemis_wayland_splash" \
  "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" \
  "$ROOT_DIR/usr/local/bin/artemis_profile_persistence" \
  "$ROOT_DIR/usr/local/bin/artemis_power_button" \
  "$ROOT_DIR/usr/local/sbin/artemis_prepare_wayland_splash" \
  "$ROOT_DIR/usr/local/sbin/artemis_splash_handoff"
chmod 0644 \
  "$ROOT_DIR/etc/systemd/system/artemis-splash-handoff.service" \
  "$ROOT_DIR/etc/systemd/system/plymouth-quit.service.d/artemis-handoff.conf" \
  "$ROOT_DIR/etc/systemd/system/plymouth-quit-wait.service.d/artemis-handoff.conf"

mkdir -p "$ROOT_DIR/etc/systemd/system" "$ROOT_DIR/etc/artemis"
sed \
  -e "s|@ARTEMIS_USER@|$IMAGE_USER|g" \
  -e "s|@ARTEMIS_HOME@|$IMAGE_HOME|g" \
  -e "s|@ARTEMIS_DATA_ROOT@|$ARTEMIS_DATA_ROOT|g" \
  "$ROOT_DIR/etc/artemis/artemis-kiosk.service.in" \
  > "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service"
sed \
  -e "s|@ARTEMIS_USER@|$IMAGE_USER|g" \
  -e "s|@ARTEMIS_HOME@|$IMAGE_HOME|g" \
  "$ROOT_DIR/etc/artemis/artemis-jack.service.in" \
  > "$ROOT_DIR/etc/systemd/system/artemis-jack.service"
sed \
  -e "s|@ARTEMIS_USER@|$IMAGE_USER|g" \
  -e "s|@ARTEMIS_HOME@|$IMAGE_HOME|g" \
  "$ROOT_DIR/etc/artemis/artemis-guitarix@.service.in" \
  > "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service"
# Older images used one shared preparation unit and a persistent Guitarix
# config. Remove the generated unit during idempotent rebuilds; preparation is
# now instance-scoped in artemis-guitarix@.service's ExecStartPre.
rm -f \
  "$ROOT_DIR/etc/artemis/artemis-guitarix-prepare.service.in" \
  "$ROOT_DIR/etc/systemd/system/artemis-guitarix-prepare.service"

mkdir -p "$ROOT_DIR/etc/sudoers.d"
# Let the unprivileged kiosk user restart only its own service, so Launchpad
# can recover after an update without being granted broad service management.
rm -f "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart"
cat > "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart" <<EOF
$IMAGE_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart artemis-kiosk.service
EOF
chown root:root "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart"
chmod 0440 "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart"

# JACK, Guitarix, the codec, and their graph are permanently resident. Remove
# the obsolete demand-driven service restart helper during idempotent rebuilds
# as well as from new images.
rm -f \
  "$ROOT_DIR/usr/local/sbin/artemis-audio-power" \
  "$ROOT_DIR/etc/sudoers.d/030-artemis-audio-power"

mkdir -p "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d"
cat > "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/override.conf" <<'EOF'
[Service]
LimitRTPRIO=79
LimitMEMLOCK=infinity
LimitNICE=0
EOF

cat > "$ROOT_DIR/etc/artemis/kiosk.env" <<EOF
ARTEMIS_HOME=$IMAGE_HOME
HOUSTON_DIR=$IMAGE_HOME/houston
LAUNCHPAD_DIR=$IMAGE_HOME/launchpad
ARTEMIS_FW_ROOT=$IMAGE_HOME/artemis-fw
HOUSTON_ARTEMIS_FW_ROOT=$IMAGE_HOME/artemis-fw
LAUNCHPAD_ARTEMIS_FW_ROOT=$IMAGE_HOME/artemis-fw
ARTEMIS_WAYLAND_TRANSFORM=$WAYLAND_TRANSFORM
# Labwc autostart owns the one required transform before any Wayland client
# paints. Prevent application launchers from submitting it again later.
LAUNCHPAD_WAYLAND_ROTATION=0
HOUSTON_WAYLAND_ROTATION=0
HOUSTON_NAM_COMPUTE_PROFILE=$NAM_COMPUTE_PROFILE
HOUSTON_SUPPORT_SIGN_URL=https://artemis-support-upload.harry-688.workers.dev/sign
PYTHONDONTWRITEBYTECODE=1
ARTEMIS_USB_TRANSFER_ENABLED=$USB_TRANSFER_ENABLED
EOF

if [ -n "${TONE3000_PUBLISHABLE_KEY:-}" ]; then
  printf 'TONE3000_PUBLISHABLE_KEY=%s\n' "$TONE3000_PUBLISHABLE_KEY" >> "$ROOT_DIR/etc/artemis/kiosk.env"
fi

cat > "$ROOT_DIR/etc/artemis/audio.env" <<EOF
ARTEMIS_AUDIO_CODEC=$AUDIO_CODEC
ARTEMIS_PREEMPT_RT_EXPECTED=$RT_KERNEL
ARTEMIS_JACK_SERVICE_MANAGED=$JACK_SERVICE_MANAGED
ARTEMIS_GUITARIX_SERVICE_MANAGED=$JACK_SERVICE_MANAGED
ARTEMIS_GUITARIX_EXECUTABLE=/usr/bin/guitarix
ARTEMIS_JACK_BUFFER_FILE=$ARTEMIS_DATA_ROOT/config/jack-buffer-size
ARTEMIS_JACK_BOOT_ENV_FILE=/run/artemis-audio/buffer.env
ARTEMIS_NAM_REFERENCE_LEVEL_DBU=$NAM_REFERENCE_LEVEL_DBU
ARTEMIS_AUDIO_IRQ_POLICY=audit-only
ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN=$AUDIO_IRQ_AUDIT_PATTERN
JACK_REALTIME=1
JACK_REALTIME_PRIORITY=80
JACK_NO_START_SERVER=1
JACK_NO_AUDIO_RESERVATION=1
JACK_SAMPLE_RATE=48000
JACK_FRAMES_PER_PERIOD=$JACK_FRAMES_PER_PERIOD
JACK_PERIODS=$JACK_PERIODS
HOUSTON_JACK_LOG=/run/artemis/jackd.log
HOUSTON_GUITARIX_PORT_A=7000
HOUSTON_GUITARIX_PORT_B=7001
HOUSTON_GUITARIX_JACK_NAME_A=houston_vl1
HOUSTON_GUITARIX_JACK_NAME_B=houston_vl2
GUITARIX_JACK_CLIENT_MODE=multi-client
EOF
if [ -x "$ROOT_DIR/usr/bin/surge-xt" ]; then
  cat >> "$ROOT_DIR/etc/artemis/audio.env" <<'EOF'
GROOVEBOX_SURGE_XT_BIN=/usr/bin/surge-xt
GROOVEBOX_AUTO_BUILD_SURGE=0
GROOVEBOX_JACK_BRIDGE_BIN=/usr/bin/groovebox-jack
EOF
fi
chmod 0644 "$ROOT_DIR/etc/artemis/audio.env"

if [ "$DATA_ENABLED" = "1" ]; then
  BROWSER_DOWNLOAD_ROOT="$ARTEMIS_DATA_ROOT/user-files"
  RECORDINGS_ROOT="$ARTEMIS_DATA_ROOT/user-files/Recordings"
  cat >> "$ROOT_DIR/etc/artemis/kiosk.env" <<EOF
XDG_CONFIG_HOME=$ARTEMIS_DATA_ROOT/config
XDG_CACHE_HOME=$ARTEMIS_DATA_ROOT/cache
XDG_DATA_HOME=$ARTEMIS_DATA_ROOT/share
XDG_STATE_HOME=$ARTEMIS_DATA_ROOT/state
APPMAN_APPS_DIR=$ARTEMIS_DATA_ROOT/applications
ARTEMIS_KIOSK_BOOT_STATE_DIR=$ARTEMIS_DATA_ROOT/state/kiosk
ARTEMIS_STATE_DIR=$ARTEMIS_DATA_ROOT/state
ARTEMIS_LABWC_CONFIG_FILE=$ARTEMIS_DATA_ROOT/config/labwc/rc.xml
ARTEMIS_LABWC_TOUCH_MOUSE_EMULATION=no
NPM_CONFIG_CACHE=$ARTEMIS_DATA_ROOT/cache/npm
npm_config_cache=$ARTEMIS_DATA_ROOT/cache/npm
NPM_CONFIG_UPDATE_NOTIFIER=false
PIP_CACHE_DIR=$ARTEMIS_DATA_ROOT/cache/pip
PIP_DISABLE_PIP_VERSION_CHECK=1
ARTEMIS_HOUSTON_ROOT=$ARTEMIS_DATA_ROOT/houston
LAUNCHPAD_STATE_DIR=$ARTEMIS_DATA_ROOT/houston/data/launchpad
LAUNCHPAD_APP_LOG_DIR=$ARTEMIS_DATA_ROOT/houston/data/logs/launchpad
LAUNCHPAD_CHROMIUM_PROFILE_DIR=$ARTEMIS_DATA_ROOT/houston/data/launchpad/chromium-profile
LAUNCHPAD_BROWSER_DOWNLOAD_ROOT=$BROWSER_DOWNLOAD_ROOT
HOUSTON_DATA_DIR=$ARTEMIS_DATA_ROOT/houston/data
GROOVEBOX_DATA_DIR=$ARTEMIS_DATA_ROOT/houston/data/groovebox
HOUSTON_RECORDINGS_DIR=$RECORDINGS_ROOT
HOUSTON_BACKEND_LOG=$ARTEMIS_DATA_ROOT/houston/data/logs/houston/backend.log
HOUSTON_AUDIO_LOG_DIR=$ARTEMIS_DATA_ROOT/houston/data/logs/houston/audio
HOUSTON_UART_LOG_DIR=$ARTEMIS_DATA_ROOT/houston/data/logs/houston
HOUSTON_PLUGIN_LOG_DIR=$ARTEMIS_DATA_ROOT/houston/data/logs/houston/plugins
HOUSTON_UI_SERVER_LOG=$ARTEMIS_DATA_ROOT/houston/data/logs/houston/ui-http.log
HOUSTON_CHROMIUM_PROFILE_DIR=$ARTEMIS_DATA_ROOT/houston/data/houston-chromium-profile
HOUSTON_LOADING_SCREEN_STATUS_FILE=$ARTEMIS_DATA_ROOT/houston/data/state/houston/loading_screen_status.json
HOUSTON_LOADING_SCREEN_PID_FILE=$ARTEMIS_DATA_ROOT/houston/data/run/houston/loading_screen.pid
ARTEMIS_USER_FILES_ROOT=$ARTEMIS_DATA_ROOT/user-files
LAUNCHPAD_USER_FILES_ROOT=$ARTEMIS_DATA_ROOT/user-files
LAUNCHPAD_USER_DOWNLOADS_DIR=$ARTEMIS_DATA_ROOT/user-files/Downloads
LAUNCHPAD_USER_RECORDINGS_DIR=$ARTEMIS_DATA_ROOT/user-files/Recordings
LAUNCHPAD_USER_UPDATES_DIR=$ARTEMIS_DATA_ROOT/user-files/Updates
LAUNCHPAD_USER_IMPORTS_DIR=$ARTEMIS_DATA_ROOT/user-files/Imports
EOF
  if [ -n "$USB_TRANSFER_SIZE" ] && [ "$USB_TRANSFER_SIZE" != "0" ]; then
    cat >> "$ROOT_DIR/etc/artemis/kiosk.env" <<EOF
LAUNCHPAD_USB_TRANSFER_HELPER=/usr/local/sbin/artemis-usb-transfer
EOF
  fi
fi

if [ "$AUDIO_CODEC" = "pcm3060" ]; then
  cat >> "$ROOT_DIR/etc/artemis/audio.env" <<'EOF'
JACK_PLAYBACK_DEVICE=hw:PCM3060,0
JACK_CAPTURE_DEVICE=hw:PCM3060,1
EOF
elif [ "$AUDIO_CODEC" = "cs4282p" ]; then
  cat >> "$ROOT_DIR/etc/artemis/audio.env" <<'EOF'
JACK_PLAYBACK_DEVICE=hw:CS4282P,0
JACK_CAPTURE_DEVICE=hw:CS4282P,0
EOF
fi

install_labwc_autostart() {
  local autostart="$1"

  mkdir -p "$(dirname "$autostart")"
  cat > "$autostart" <<'EOF'
#!/usr/bin/env bash
# Establish Launchpad's final output orientation before the Wayland copy of the
# splash is painted. Plymouth retains its correctly oriented frame until then.
/usr/local/bin/artemis_rotate_wayland || true
/usr/local/bin/artemis_wayland_splash &
/usr/local/bin/artemis_configure_labwc_touch || true
/usr/local/bin/start_artemis_launchpad_wayland &
EOF
  chmod +x "$autostart"
}

install_labwc_autostart "$ROOT_DIR$IMAGE_HOME/.config/labwc/autostart"
if [ "$DATA_ENABLED" = "1" ]; then
  install_labwc_autostart "$ROOT_DIR$ARTEMIS_DATA_ROOT/config/labwc/autostart"
fi

"$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "$IMAGE_HOME/.config"
if [ "$DATA_ENABLED" = "1" ]; then
  "$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "$ARTEMIS_DATA_ROOT/config/labwc"
fi

mkdir -p "$ROOT_DIR/etc/systemd/system/multi-user.target.wants"
ln -sfn ../artemis-audio-codec-init.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-audio-codec-init.service"
ln -sfn ../artemis-audio-irq-audit.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-audio-irq-audit.service"
ln -sfn ../artemis-power-button.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-power-button.service"
ln -sfn ../artemis-jack.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-jack.service"
ln -sfn ../artemis-guitarix@.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-guitarix@vl1.service"
ln -sfn ../artemis-guitarix@.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-guitarix@vl2.service"

if [ "$ENABLE_KIOSK" = "1" ]; then
  ln -sfn ../artemis-kiosk.service "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-kiosk.service"
  ln -sfn ../artemis-splash-handoff.service \
    "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-splash-handoff.service"
  ln -sfn /dev/null "$ROOT_DIR/etc/systemd/system/getty@tty1.service"
  log "enabled artemis-kiosk.service"
else
  rm -f "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-kiosk.service"
  rm -f "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-splash-handoff.service"
  rm -f \
    "$ROOT_DIR/etc/systemd/system/plymouth-quit.service.d/artemis-handoff.conf" \
    "$ROOT_DIR/etc/systemd/system/plymouth-quit-wait.service.d/artemis-handoff.conf"
  rmdir \
    "$ROOT_DIR/etc/systemd/system/plymouth-quit.service.d" \
    "$ROOT_DIR/etc/systemd/system/plymouth-quit-wait.service.d" 2>/dev/null || true
  if [ "$(readlink "$ROOT_DIR/etc/systemd/system/getty@tty1.service" 2>/dev/null || true)" = "/dev/null" ]; then
    rm -f "$ROOT_DIR/etc/systemd/system/getty@tty1.service"
  fi
  log "installed kiosk files without enabling artemis-kiosk.service"
fi
