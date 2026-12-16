#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
CONFIGURE_BOOT="$REPO_ROOT/build/scripts/configure_boot.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-configure-boot-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
BOOT_DIR="$WORK_DIR/boot"
STUB_DIR="$WORK_DIR/bin"
mkdir -p "$ROOT_DIR" "$BOOT_DIR" "$STUB_DIR"

cat > "$BOOT_DIR/config.txt" <<'EOF'
# Upstream Raspberry Pi OS settings
[cm5]
  dtoverlay = dwc2,dr_mode=host # inherited host role
# dtoverlay=dwc2,dr_mode=host
[all]
arm_64bit=1
arm_freq=1500
# Stale codec settings from a prior PCM3060 profile must be replaced.
gpio=4=a0,np
dtoverlay=artemis-pcm3060
dtdebug=1
uart_2ndstage=1
EOF

cat > "$BOOT_DIR/cmdline.txt" <<'EOF'
console=serial0,115200 console=tty1 root=PARTUUID=fixture rw nosplash loglevel=7 systemd.show_status=true rd.systemd.show_status=true udev.log_priority=7 rd.udev.log_level=7 vt.global_cursor_default=1 plymouth.enable=0 debug ignore_loglevel earlycon earlyprintk=serial initcall_debug keep_bootcon systemd.log_level=debug systemd.log_target=console rd.systemd.log_target=console
EOF

# configure_boot.sh normally runs as root. Ownership is outside this fixture's
# scope, so replace only chown while exercising the real configuration script.
cat > "$STUB_DIR/chown" <<'EOF'
#!/usr/bin/env sh
exit 0
EOF
chmod +x "$STUB_DIR/chown"

# BSD cp returns a failure when -n skips an existing backup, while GNU cp on
# the Linux build host succeeds. Keep the fixture portable while preserving
# the builder's no-clobber behavior.
cat > "$STUB_DIR/cp" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [ "${1:-}" = "-n" ]; then
  source="$2"
  target="$3"
  [ -e "$target" ] || /bin/cp "$source" "$target"
  exit 0
fi
exec /bin/cp "$@"
EOF
chmod +x "$STUB_DIR/cp"

run_configure_boot() {
  PATH="$STUB_DIR:$PATH" \
    ARTEMIS_IMAGE_BOOT_DIR="$BOOT_DIR" \
    ARTEMIS_CONFIG_FRAGMENT="$REPO_ROOT/build/config/artemis-config.txt" \
    ARTEMIS_AUDIO_CODEC=none \
    ARTEMIS_RT_KERNEL=0 \
    ARTEMIS_AB_BOOT_LAYOUT=0 \
    "$CONFIGURE_BOOT" "$ROOT_DIR"
}

run_configure_boot_default_codec() {
  env -u ARTEMIS_AUDIO_CODEC \
    PATH="$STUB_DIR:$PATH" \
    ARTEMIS_IMAGE_BOOT_DIR="$BOOT_DIR" \
    ARTEMIS_CONFIG_FRAGMENT="$REPO_ROOT/build/config/artemis-config.txt" \
    ARTEMIS_RT_KERNEL=0 \
    ARTEMIS_AB_BOOT_LAYOUT=0 \
    "$CONFIGURE_BOOT" "$ROOT_DIR"
}

run_configure_boot_display_a() {
  ARTEMIS_DISPLAY_TYPE=A run_configure_boot
}

assert_normalised() {
  local active_dwc2_count console_count

  if grep -Eq '^[[:space:]]*dtoverlay[[:space:]]*=[[:space:]]*dwc2[^#]*dr_mode[[:space:]]*=[[:space:]]*host' "$BOOT_DIR/config.txt"; then
    printf 'active inherited DWC2 host mode remains\n' >&2
    exit 1
  fi

  active_dwc2_count="$(grep -Ec '^[[:space:]]*dtoverlay[[:space:]]*=[[:space:]]*dwc2([[:space:],]|$)' "$BOOT_DIR/config.txt")"
  if [ "$active_dwc2_count" -ne 1 ]; then
    printf 'expected one active DWC2 overlay, found %s\n' "$active_dwc2_count" >&2
    exit 1
  fi

  grep -qxF 'dtoverlay=dwc2,dr_mode=peripheral' "$BOOT_DIR/config.txt"
  grep -qxF '# dtoverlay=dwc2,dr_mode=host' "$BOOT_DIR/config.txt"
  grep -qxF 'uart_2ndstage=0' "$BOOT_DIR/config.txt"
  grep -qxF 'arm_freq=2400' "$BOOT_DIR/config.txt"
  [ "$(grep -Ec '^[[:space:]]*arm_freq[[:space:]]*=' "$BOOT_DIR/config.txt")" -eq 1 ]
  if grep -Eq '^[[:space:]]*(dtdebug=1|uart_2ndstage=1)([[:space:]]|$)' "$BOOT_DIR/config.txt"; then
    printf 'firmware debug output remains enabled\n' >&2
    exit 1
  fi

  for token in \
    console=tty3 \
    quiet \
    splash \
    loglevel=0 \
    logo.nologo \
    plymouth.ignore-serial-consoles \
    vt.global_cursor_default=0 \
    systemd.show_status=false \
    rd.systemd.show_status=false \
    udev.log_priority=3 \
    rd.udev.log_level=3
  do
    tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -qxF "$token"
    [ "$(tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -cxF "$token")" -eq 1 ]
  done

  console_count="$(tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -c '^console=' || true)"
  [ "$console_count" -eq 1 ]
  if grep -Eq '(^|[[:space:]])(nosplash|plymouth\.enable=0|debug|ignore_loglevel|earlycon(=|[[:space:]]|$)|earlyprintk(=|[[:space:]]|$)|initcall_debug|keep_bootcon|systemd\.log_level=debug|systemd\.log_target=console|rd\.systemd\.log_target=console|console=(serial0|ttyAMA0|ttyS0|tty1)(,|[[:space:]]|$))' "$BOOT_DIR/cmdline.txt"; then
    printf 'visible console or splash-disabling argument remains\n' >&2
    exit 1
  fi
}

run_configure_boot
assert_normalised
if grep -Eq 'dtoverlay=artemis-(pcm3060|cs4282p)' "$BOOT_DIR/config.txt"; then
  printf 'codec overlay remains with ARTEMIS_AUDIO_CODEC=none\n' >&2
  exit 1
fi

# Reconfiguration must remain idempotent and must not duplicate the overlay.
run_configure_boot
assert_normalised

# With no override, the image boot configuration must select CS4282P.
run_configure_boot_default_codec
assert_normalised
grep -qxF 'dtoverlay=artemis-cs4282p' "$BOOT_DIR/config.txt"
if grep -qxF 'dtoverlay=artemis-pcm3060' "$BOOT_DIR/config.txt"; then
  printf 'PCM3060 overlay selected by the default codec profile\n' >&2
  exit 1
fi

ARTEMIS_CLOCK_SPEED=2800MHz run_configure_boot
grep -qxF 'arm_freq=2800' "$BOOT_DIR/config.txt"

# Type A uses the unsuffixed overlay argument; switching back to type B must
# replace it rather than leaving both display overlays active.
run_configure_boot_display_a
grep -qxF 'dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inch,dsi0' "$BOOT_DIR/config.txt"
if grep -qxF 'dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inchB,dsi0' "$BOOT_DIR/config.txt"; then
  printf 'type B display overlay remains after selecting type A\n' >&2
  exit 1
fi
run_configure_boot
grep -qxF 'dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inchB,dsi0' "$BOOT_DIR/config.txt"
if [ "$(grep -Ec '^dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inch(B)?,dsi0$' "$BOOT_DIR/config.txt")" -ne 1 ]; then
  printf 'expected exactly one Waveshare display overlay\n' >&2
  exit 1
fi

# PREEMPT_RT boots must opt into forced IRQ threading exactly once. Returning
# the same image to a non-RT profile must remove the RT-only argument.
RT_RELEASE="6.12.0-rpi-v8-rt"
mkdir -p "$ROOT_DIR/lib/modules/$RT_RELEASE" "$ROOT_DIR/boot"
touch "$ROOT_DIR/boot/vmlinuz-$RT_RELEASE" "$ROOT_DIR/boot/initrd.img-$RT_RELEASE"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_IMAGE_BOOT_DIR="$BOOT_DIR" \
  ARTEMIS_CONFIG_FRAGMENT="$REPO_ROOT/build/config/artemis-config.txt" \
  ARTEMIS_AUDIO_CODEC=none \
  ARTEMIS_RT_KERNEL=1 \
  ARTEMIS_KERNEL_RELEASE="$RT_RELEASE" \
  ARTEMIS_AB_BOOT_LAYOUT=0 \
  "$CONFIGURE_BOOT" "$ROOT_DIR"
[ "$(tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -cxF threadirqs)" -eq 1 ]

run_configure_boot
if tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -qxF threadirqs; then
  printf 'threadirqs remains enabled after selecting a non-RT boot\n' >&2
  exit 1
fi

printf 'configure_boot DWC2 and default codec tests passed\n'
