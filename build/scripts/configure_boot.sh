#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_boot.sh ROOT_DIR

Patches /boot/firmware/config.txt and cmdline.txt in a mounted image.

Optional:
  ARTEMIS_AUDIO_CODEC=pcm3060|cs4282p|none  Default: cs4282p
  ARTEMIS_DISPLAY_TYPE=A|B         Waveshare display type, default: B
  ARTEMIS_CLOCK_SPEED=SPEED       CPU clock speed, default: 2.4GHz
  ARTEMIS_RT_KERNEL=1              Pin boot to selected PREEMPT_RT kernel
  ARTEMIS_KERNEL_RELEASE=RELEASE   Pin boot to an explicit kernel release
  ARTEMIS_AB_BOOT_LAYOUT=1         Generate boot-partition-specific cmdlines
  ARTEMIS_ROOTFS_0_PARTUUID=UUID   Rootfs A PARTUUID for full boot A/B
  ARTEMIS_ROOTFS_1_PARTUUID=UUID   Rootfs B PARTUUID for full boot A/B
USAGE
}

install_kernel_boot_assets() {
  local release="$1"
  local kernel_lib="$ROOT_DIR/usr/lib/linux-image-$release"
  local source target asset copied

  for asset in "vmlinuz-$release" "initrd.img-$release"; do
    source="$ROOT_DIR/boot/$asset"
    target="$BOOT_DIR/$asset"
    [ -f "$source" ] || die "kernel boot asset not found: $source"
    install -m 0644 "$source" "$target"
  done

  if [ -d "$kernel_lib/broadcom" ]; then
    copied=0
    for source in "$kernel_lib/broadcom"/*.dtb; do
      [ -e "$source" ] || continue
      install -m 0644 "$source" "$BOOT_DIR/$(basename "$source")"
      copied=1
    done
    [ "$copied" = "1" ] || die "no DTBs found in $kernel_lib/broadcom"
  fi

  if [ -d "$kernel_lib/overlays" ]; then
    install -d "$BOOT_DIR/overlays"
    copied=0
    for source in "$kernel_lib/overlays"/*.dtb* "$kernel_lib/overlays/README"; do
      [ -e "$source" ] || continue
      install -m 0644 "$source" "$BOOT_DIR/overlays/$(basename "$source")"
      copied=1
    done
    [ "$copied" = "1" ] || die "no overlays found in $kernel_lib/overlays"
  fi
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

ROOT_DIR="$1"
BOOT_DIR="${ARTEMIS_IMAGE_BOOT_DIR:-$ROOT_DIR/boot/firmware}"
FRAGMENT="${ARTEMIS_CONFIG_FRAGMENT:-$(repo_root_from_script)/build/config/artemis-config.txt}"
DISPLAY_TYPE="${ARTEMIS_DISPLAY_TYPE:-B}"
AUDIO_CODEC="${ARTEMIS_AUDIO_CODEC:-cs4282p}"
CLOCK_SPEED="${ARTEMIS_CLOCK_SPEED:-2.4GHz}"
RT_KERNEL="${ARTEMIS_RT_KERNEL:-0}"
REQUESTED_KERNEL_RELEASE="${ARTEMIS_KERNEL_RELEASE:-}"
AB_BOOT_LAYOUT="${ARTEMIS_AB_BOOT_LAYOUT:-0}"
ROOTFS_0_PARTUUID="${ARTEMIS_ROOTFS_0_PARTUUID:-}"
ROOTFS_1_PARTUUID="${ARTEMIS_ROOTFS_1_PARTUUID:-}"
BOOT_KERNEL_RELEASE=""

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -d "$BOOT_DIR" ] || die "boot firmware directory not found: $BOOT_DIR"
[ -f "$FRAGMENT" ] || die "config fragment not found: $FRAGMENT"
validate_audio_codec_name "$AUDIO_CODEC"
validate_display_type "$DISPLAY_TYPE"
CLOCK_SPEED_MHZ="$(clock_speed_to_mhz "$CLOCK_SPEED")" ||
  die "ARTEMIS_CLOCK_SPEED must be a positive GHz or MHz value, for example 2.4GHz or 2400MHz"
case "$RT_KERNEL" in
  0|1) ;;
  *) die "ARTEMIS_RT_KERNEL must be 0 or 1" ;;
esac
case "$AB_BOOT_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_BOOT_LAYOUT must be 0 or 1" ;;
esac
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  [ -n "$ROOTFS_0_PARTUUID" ] || die "ARTEMIS_ROOTFS_0_PARTUUID is required with ARTEMIS_AB_BOOT_LAYOUT=1"
  [ -n "$ROOTFS_1_PARTUUID" ] || die "ARTEMIS_ROOTFS_1_PARTUUID is required with ARTEMIS_AB_BOOT_LAYOUT=1"
fi

CONFIG_TXT="$BOOT_DIR/config.txt"
CMDLINE_TXT="$BOOT_DIR/cmdline.txt"

[ -f "$CONFIG_TXT" ] || die "config.txt not found: $CONFIG_TXT"
[ -f "$CMDLINE_TXT" ] || die "cmdline.txt not found: $CMDLINE_TXT"

cp -n "$CONFIG_TXT" "$CONFIG_TXT.artemis-bak"
cp -n "$CMDLINE_TXT" "$CMDLINE_TXT.artemis-bak"

if [ "$RT_KERNEL" = "1" ] || [ -n "$REQUESTED_KERNEL_RELEASE" ]; then
  BOOT_KERNEL_RELEASE="$(select_kernel_release "$ROOT_DIR" "$REQUESTED_KERNEL_RELEASE")"
  install_kernel_boot_assets "$BOOT_KERNEL_RELEASE"
fi

TMP_CONFIG="$(mktemp "$CONFIG_TXT.XXXXXX")"
awk '
  /^# BEGIN ARTEMIS OS PHASE1$/ { skip = 1; next }
  /^# END ARTEMIS OS PHASE1$/ { skip = 0; next }
  /^# BEGIN ARTEMIS A\/B BOOT$/ { skip = 1; next }
  /^# END ARTEMIS A\/B BOOT$/ { skip = 0; next }
  # Codec selection is owned by ARTEMIS_AUDIO_CODEC. Remove either previous
  # profile before appending the selected fragment so profile changes cannot
  # leave two codec overlays active.
  /^[[:space:]]*dtoverlay[[:space:]]*=[[:space:]]*artemis-(pcm3060|cs4282p)([[:space:],#]|$)/ { next }
  # The display overlay is owned by ARTEMIS_DISPLAY_TYPE.
  /^[[:space:]]*dtoverlay[[:space:]]*=[[:space:]]*vc4-kms-dsi-waveshare-panel,6_25_inch(A|B)?,dsi0([[:space:]#]|$)/ { next }
  /^[[:space:]]*gpio[[:space:]]*=[[:space:]]*4[[:space:]]*=[[:space:]]*a0,np([[:space:],#]|$)/ { next }
  /^# (PCM3060|CS4282P) bring-up$/ { next }
  /^# Requires the artemis-(pcm3060|cs4282p) overlay to be installed\.$/ { next }
  /^# GPIO4 supplies the codec MCLK through GPCLK0\.$/ { next }
  # CPU clock selection is owned by ARTEMIS_CLOCK_SPEED.
  /^[[:space:]]*arm_freq[[:space:]]*=/ { next }
  # The Raspberry Pi OS CM5 base image can enable DWC2 in host mode. Artemis
  # owns the DWC2 role and appends its peripheral-mode setting below, so drop
  # any active inherited DWC2 overlay instead of leaving conflicting roles.
  /^[[:space:]]*dtoverlay[[:space:]]*=[[:space:]]*dwc2([[:space:],]|$)/ { next }
  # Firmware/device-tree debug output is never part of the product boot. The
  # Artemis fragment appends an explicit quiet second-stage policy below.
  /^[[:space:]]*(dtdebug|uart_2ndstage)[[:space:]]*=/ { next }
  !skip { print }
' "$CONFIG_TXT" > "$TMP_CONFIG"
printf '\n' >> "$TMP_CONFIG"
awk -v display_type="$DISPLAY_TYPE" '
  /^# END ARTEMIS OS PHASE1$/ { next }
  /^# Waveshare 6\.25 inch DSI \(type [AB]\) display on DSI0$/ {
    printf "# Waveshare 6.25 inch DSI (type %s) display on DSI0\n", display_type
    next
  }
  /^[[:space:]]*dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inch(A|B)?,dsi0([[:space:]#]|$)/ {
    printf "dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inch%s,dsi0\n", display_type == "B" ? "B" : ""
    next
  }
  { print }
' "$FRAGMENT" >> "$TMP_CONFIG"
if [ "$AUDIO_CODEC" != "none" ]; then
  CODEC_FRAGMENT="${ARTEMIS_AUDIO_CODEC_FRAGMENT:-$(repo_root_from_script)/build/config/audio-codecs/$AUDIO_CODEC.txt}"
  [ -f "$CODEC_FRAGMENT" ] || die "audio codec config fragment not found for $AUDIO_CODEC: $CODEC_FRAGMENT"
  printf '\n' >> "$TMP_CONFIG"
  cat "$CODEC_FRAGMENT" >> "$TMP_CONFIG"
fi
if [ -n "$BOOT_KERNEL_RELEASE" ]; then
  printf '\n# Kernel selection\n' >> "$TMP_CONFIG"
  printf 'kernel=vmlinuz-%s\n' "$BOOT_KERNEL_RELEASE" >> "$TMP_CONFIG"
  printf 'initramfs initrd.img-%s followkernel\n' "$BOOT_KERNEL_RELEASE" >> "$TMP_CONFIG"
fi
printf '\n# CPU clock\n' >> "$TMP_CONFIG"
printf 'arm_freq=%s\n' "$CLOCK_SPEED_MHZ" >> "$TMP_CONFIG"
printf '# END ARTEMIS OS PHASE1\n' >> "$TMP_CONFIG"
mv "$TMP_CONFIG" "$CONFIG_TXT"

CMDLINE="$(
  tr ' ' '\n' < "$CMDLINE_TXT" |
    awk '
      /^$/ { next }
      /^console=/ { next }
      /^loglevel=/ { next }
      /^systemd\.show_status=/ { next }
      /^rd\.systemd\.show_status=/ { next }
      /^udev\.log_priority=/ { next }
      /^rd\.udev\.log_level=/ { next }
      /^vt\.global_cursor_default=/ { next }
      /^plymouth\.enable=/ { next }
      /^threadirqs$/ { next }
      /^earlycon(=|$)/ { next }
      /^earlyprintk(=|$)/ { next }
      /^(debug|ignore_loglevel|initcall_debug|keep_bootcon)$/ { next }
      /^systemd\.log_level=debug$/ { next }
      /^systemd\.log_target=console$/ { next }
      /^rd\.systemd\.log_target=console$/ { next }
      /^(quiet|splash|nosplash|logo\.nologo|plymouth\.ignore-serial-consoles)$/ { next }
      !seen[$0]++ { print }
    ' |
    xargs
)"
CMDLINE="$CMDLINE console=tty3 quiet splash loglevel=0 logo.nologo plymouth.ignore-serial-consoles vt.global_cursor_default=0 systemd.show_status=false rd.systemd.show_status=false udev.log_priority=3 rd.udev.log_level=3"
if [ "$RT_KERNEL" = "1" ]; then
  CMDLINE="$CMDLINE threadirqs"
fi
CMDLINE="$(printf '%s' "$CMDLINE" | xargs)"
printf '%s\n' "$CMDLINE" > "$CMDLINE_TXT"

if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  CMDLINE_BASE=" $CMDLINE "
  CMDLINE_BASE="$(printf '%s' "$CMDLINE_BASE" | tr ' ' '\n' |
    awk -F= '$1 != "root" && $1 != "rauc.slot" && $1 != "" { print }' |
    xargs)"
  printf '%s root=PARTUUID=%s rauc.slot=rootfs.0\n' "$CMDLINE_BASE" "$ROOTFS_0_PARTUUID" | xargs > "$BOOT_DIR/cmdline.rootfs.0.txt"
  printf '%s root=PARTUUID=%s rauc.slot=rootfs.1\n' "$CMDLINE_BASE" "$ROOTFS_1_PARTUUID" | xargs > "$BOOT_DIR/cmdline.rootfs.1.txt"
  cp "$BOOT_DIR/cmdline.rootfs.0.txt" "$CMDLINE_TXT"

  cat >> "$CONFIG_TXT" <<'EOF'

# BEGIN ARTEMIS A/B BOOT
# Full A/B boot command line selection
[boot_partition=2]
cmdline=cmdline.rootfs.0.txt
[boot_partition=3]
cmdline=cmdline.rootfs.1.txt
[all]
# END ARTEMIS A/B BOOT
EOF
fi

: > "$BOOT_DIR/ssh"

mkdir -p "$ROOT_DIR/etc/modules-load.d"
cat > "$ROOT_DIR/etc/modules-load.d/artemis-i2c.conf" <<'EOF'
i2c-dev
EOF
chown root:root "$ROOT_DIR/etc/modules-load.d/artemis-i2c.conf"
chmod 0644 "$ROOT_DIR/etc/modules-load.d/artemis-i2c.conf"

log "configured Artemis boot files"
