#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: validate_image.sh ROOT_DIR

Performs static checks against a mounted Phase 1 Artemis image.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_HOME="/home/$IMAGE_USER"
APP_ROOT="$IMAGE_HOME/artemis-os"
BOOT_DIR="${ARTEMIS_IMAGE_BOOT_DIR:-$ROOT_DIR/boot/firmware}"
AUDIO_CODEC="${ARTEMIS_AUDIO_CODEC:-cs4282p}"
DISPLAY_TYPE="${ARTEMIS_DISPLAY_TYPE:-B}"
WAYLAND_TRANSFORM="${ARTEMIS_WAYLAND_TRANSFORM:-270}"
JACK_PROFILE="${ARTEMIS_JACK_PROFILE:-32/2}"
NAM_COMPUTE_PROFILE="${ARTEMIS_NAM_COMPUTE_PROFILE:-a2-full}"
AUDIO_IRQ_AUDIT_PATTERN="${ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN:-}"
RT_KERNEL="${ARTEMIS_RT_KERNEL:-0}"
REQUESTED_KERNEL_RELEASE="${ARTEMIS_KERNEL_RELEASE:-}"
SKIP_APP_INIT="${ARTEMIS_SKIP_APP_INIT:-0}"
ENABLE_KIOSK="${ARTEMIS_ENABLE_KIOSK:-1}"
ARTEMIS_DATA_ROOT="${ARTEMIS_DATA_ROOT:-/data/artemis}"
USB_TRANSFER_SIZE="${ARTEMIS_USB_TRANSFER_SIZE-2G}"
READONLY_ROOT="${ARTEMIS_READONLY_ROOT:-0}"
ENABLE_GITHUB_SSH="${ARTEMIS_ENABLE_GITHUB_SSH:-0}"
GITHUB_SSH_KEY_COUNT="${ARTEMIS_GITHUB_SSH_KEY_COUNT:-0}"
GITHUB_KNOWN_HOSTS="${ARTEMIS_GITHUB_KNOWN_HOSTS:-$(repo_root_from_script)/build/config/github-known-hosts}"
RELEASE_CHANNEL="${ARTEMIS_RELEASE_CHANNEL:-development}"
GUITARIX_VERSION="${ARTEMIS_GUITARIX_VERSION:-0.47.1}"
SURGE_OPTIONAL="${ARTEMIS_SURGE_OPTIONAL:-1}"
AB_LAYOUT="${ARTEMIS_AB_LAYOUT:-0}"
AB_BOOT_LAYOUT="${ARTEMIS_AB_BOOT_LAYOUT:-0}"
RAUC_COMPATIBLE="${ARTEMIS_RAUC_COMPATIBLE:-artemis-cm5}"
RELEASE_NOTES_VERSION="${ARTEMIS_RELEASE_NOTES_VERSION:-}"
SPLASH_IMAGE="${ARTEMIS_SPLASH_IMAGE:-$(repo_root_from_script)/build/config/splash_screen.png}"
WAYLAND_SPLASH_IMAGE="${ARTEMIS_WAYLAND_SPLASH_IMAGE:-$(repo_root_from_script)/build/config/splash_screen_wayland.png}"
SOURCE_LOCK="$(repo_root_from_script)/build/config/source-lock.env"
[ -f "$SOURCE_LOCK" ] || {
  printf '[artemis-build] source lock is missing: %s\n' "$SOURCE_LOCK" >&2
  exit 2
}
# Repository-controlled assignments only.
# shellcheck disable=SC1090
. "$SOURCE_LOCK"
LABWC_PACKAGE_VERSION="${ARTEMIS_LOCK_LABWC_VERSION}-${ARTEMIS_LOCK_LABWC_DEBIAN_REVISION}+artemis${ARTEMIS_LOCK_LABWC_PACKAGE_REVISION}"
case "$JACK_PROFILE" in
  32/2) EXPECTED_JACK_FRAMES=32; EXPECTED_JACK_PERIODS=2 ;;
  64/2) EXPECTED_JACK_FRAMES=64; EXPECTED_JACK_PERIODS=2 ;;
  128/2) EXPECTED_JACK_FRAMES=128; EXPECTED_JACK_PERIODS=2 ;;
  128/3) EXPECTED_JACK_FRAMES=128; EXPECTED_JACK_PERIODS=3 ;;
  256/2) EXPECTED_JACK_FRAMES=256; EXPECTED_JACK_PERIODS=2 ;;
  *)
    printf '[artemis-build] invalid ARTEMIS_JACK_PROFILE: %s\n' \
      "$JACK_PROFILE" >&2
    exit 2
    ;;
esac
case "$NAM_COMPUTE_PROFILE" in
  a2-lite|a2-full) ;;
  a2-standard) NAM_COMPUTE_PROFILE=a2-full ;;
  *)
    printf '[artemis-build] invalid ARTEMIS_NAM_COMPUTE_PROFILE: %s\n' \
      "$NAM_COMPUTE_PROFILE" >&2
    exit 2
    ;;
esac
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  RAUC_BOOTLOADER="${ARTEMIS_RAUC_BOOTLOADER:-custom}"
  RAUC_ACTIVATE_INSTALLED="${ARTEMIS_RAUC_ACTIVATE_INSTALLED:-true}"
else
  RAUC_BOOTLOADER="${ARTEMIS_RAUC_BOOTLOADER:-noop}"
  RAUC_ACTIVATE_INSTALLED="${ARTEMIS_RAUC_ACTIVATE_INSTALLED:-false}"
fi
RAUC_ROOTFS_0_DEVICE="${ARTEMIS_RAUC_ROOTFS_0_DEVICE:-/dev/disk/by-partlabel/rootfs-a}"
RAUC_ROOTFS_1_DEVICE="${ARTEMIS_RAUC_ROOTFS_1_DEVICE:-/dev/disk/by-partlabel/rootfs-b}"
RAUC_BOOTFS_0_DEVICE="${ARTEMIS_RAUC_BOOTFS_0_DEVICE:-}"
RAUC_BOOTFS_1_DEVICE="${ARTEMIS_RAUC_BOOTFS_1_DEVICE:-}"
BOOTSEL_DEVICE="${ARTEMIS_BOOTSEL_DEVICE:-}"
SELECTOR_DIR="${ARTEMIS_IMAGE_SELECTOR_DIR:-${SELECTOR_DIR:-}}"
failures=0
PINNED_KERNEL_RELEASE=""

check() {
  if "$@"; then
    return 0
  fi
  printf '[artemis-build] validation failed: %s\n' "$*" >&2
  failures=$((failures + 1))
}

check_file_contains() {
  local file="$1"
  local pattern="$2"
  if ! grep -qF "$pattern" "$file"; then
    printf '[artemis-build] validation failed: %s does not contain %s\n' "$file" "$pattern" >&2
    failures=$((failures + 1))
  fi
}

check_file_mode() {
  local file="$1"
  local expected="$2"
  local actual

  actual="$(stat -c '%a' "$file" 2>/dev/null || true)"
  if [ "$actual" != "$expected" ]; then
    printf '[artemis-build] validation failed: %s mode is %s, expected %s\n' "$file" "${actual:-missing}" "$expected" >&2
    failures=$((failures + 1))
  fi
}

check_owner_group() {
  local path="$1"
  local expected="$2"
  local actual

  actual="$(stat -c '%u:%g' "$path" 2>/dev/null || true)"
  if [ "$actual" != "$expected" ]; then
    printf '[artemis-build] validation failed: %s owner/group is %s, expected %s\n' "$path" "${actual:-missing}" "$expected" >&2
    failures=$((failures + 1))
  fi
}

manifest_value() {
  local manifest="$1"
  local key="$2"

  awk -F= -v key="$key" '
    $1 == key {
      sub(/^[^=]*=/, "")
      print
      exit
    }
  ' "$manifest"
}

asset_tree_digest() {
  local root="$1"
  local path rel kind mode digest

  {
    printf 'artemis-app-assets-v1\0'
    while IFS= read -r -d '' path; do
      rel="${path#"$root"/}"
      mode="$(stat -c '%a' "$path")"
      if [ -L "$path" ]; then
        kind=symlink
        digest="$(readlink "$path")"
      else
        kind=file
        digest="$(sha256sum "$path" | awk '{ print $1 }')"
      fi
      printf 'dist\0%s\0%s\0%s\0%s\0' "$rel" "$kind" "$mode" "$digest"
    done < <(find "$root" -mindepth 1 \( -type f -o -type l \) -print0 | sort -z)
  } | sha256sum | awk '{ print $1 }'
}

validate_app_asset_manifest() {
  local app="$1"
  local manifest="$ROOT_DIR/etc/artemis/app-assets/$app.manifest"
  local dist="$ROOT_DIR$APP_ROOT/src/$app/ui/dist"
  local expected_sha actual_sha input_sha

  if [ ! -f "$manifest" ]; then
    printf '[artemis-build] validation failed: prepared %s UI manifest is missing\n' "$app" >&2
    failures=$((failures + 1))
    return
  fi
  check_file_contains "$manifest" "format=artemis-app-assets-v1"
  check_file_contains "$manifest" "app=$app"
  input_sha="$(manifest_value "$manifest" input_sha256)"
  expected_sha="$(manifest_value "$manifest" dist_sha256)"
  if [ "$(printf '%s\n%s\n' "$input_sha" "$expected_sha" | grep -Ec '^[0-9a-f]{64}$')" -ne 2 ]; then
      printf '[artemis-build] validation failed: %s UI manifest has invalid content hashes\n' "$app" >&2
      failures=$((failures + 1))
      return
  fi
  if [ ! -f "$dist/index.html" ]; then
    printf '[artemis-build] validation failed: prepared %s UI dist/index.html is missing\n' "$app" >&2
    failures=$((failures + 1))
    return
  fi
  actual_sha="$(asset_tree_digest "$dist")"
  if [ "$actual_sha" != "$expected_sha" ]; then
    printf '[artemis-build] validation failed: prepared %s UI digest is %s, expected %s\n' \
      "$app" "$actual_sha" "$expected_sha" >&2
    failures=$((failures + 1))
  fi
  check test ! -e "$ROOT_DIR$APP_ROOT/src/$app/ui/node_modules"
  if [ "$app" = launchpad ]; then
    local suffix asset
    for suffix in js css; do
      asset="$ROOT_DIR$APP_ROOT/src/launchpad/webkiosk/dismiss_extension/onscreen-keyboard.$suffix"
      expected_sha="$(manifest_value "$manifest" "webkiosk_osk_${suffix}_sha256")"
      if [ ! -s "$asset" ] || [ "$(sha256sum "$asset" 2>/dev/null | awk '{ print $1 }')" != "$expected_sha" ]; then
        printf '[artemis-build] validation failed: Launchpad keyboard %s is missing or its digest does not match\n' "$suffix" >&2
        failures=$((failures + 1))
      fi
    done
  fi
}

check_user_in_group() {
  local user="$1"
  local group="$2"

  if ! awk -F: -v user="$user" -v group="$group" '
    $1 == group {
      count = split($4, members, ",")
      for (i = 1; i <= count; i++) {
        if (members[i] == user) {
          found = 1
        }
      }
    }
    END {
      exit !found
    }
  ' "$ROOT_DIR/etc/group"; then
    printf '[artemis-build] validation failed: user %s is not a member of group %s\n' "$user" "$group" >&2
    failures=$((failures + 1))
  fi
}

check_symlink_target() {
  local link="$1"
  local expected="$2"
  local actual

  actual="$(readlink "$link" 2>/dev/null || true)"
  if [ "$actual" != "$expected" ]; then
    printf '[artemis-build] validation failed: %s points to %s, expected %s\n' "$link" "${actual:-missing}" "$expected" >&2
    failures=$((failures + 1))
  fi
}

check_cmdline_has_token() {
  local token="$1"
  if ! tr '\n' ' ' < "$BOOT_DIR/cmdline.txt" | grep -Eq "(^|[[:space:]])$token([[:space:]]|$)"; then
    printf '[artemis-build] validation failed: cmdline.txt does not contain token %s\n' "$token" >&2
    failures=$((failures + 1))
  fi
}

check_cmdline_lacks_token() {
  local token="$1"
  if tr '\n' ' ' < "$BOOT_DIR/cmdline.txt" | grep -Eq "(^|[[:space:]])$token([[:space:]]|$)"; then
    printf '[artemis-build] validation failed: cmdline.txt contains forbidden token %s\n' "$token" >&2
    failures=$((failures + 1))
  fi
}

check_fstab_root_has_option() {
  local option="$1"
  if ! awk -v option="$option" '
    /^[[:space:]]*#/ || NF < 4 { next }
    $2 == "/" {
      count = split($4, options, ",")
      for (i = 1; i <= count; i++) {
        if (options[i] == option) {
          found = 1
        }
      }
      seen_root = 1
    }
    END {
      exit !(seen_root && found)
    }
  ' "$ROOT_DIR/etc/fstab"; then
    printf '[artemis-build] validation failed: root fstab entry does not include %s\n' "$option" >&2
    failures=$((failures + 1))
  fi
}

check_fstab_root_lacks_option() {
  local option="$1"
  if awk -v option="$option" '
    /^[[:space:]]*#/ || NF < 4 { next }
    $2 == "/" {
      count = split($4, options, ",")
      for (i = 1; i <= count; i++) {
        if (options[i] == option) {
          found = 1
        }
      }
      seen_root = 1
    }
    END {
      exit !(seen_root && found)
    }
  ' "$ROOT_DIR/etc/fstab"; then
    printf '[artemis-build] validation failed: root fstab entry includes forbidden %s\n' "$option" >&2
    failures=$((failures + 1))
  fi
}

check_fstab_mount_source() {
  local mountpoint="$1"
  local expected="$2"
  local actual

  actual="$(awk -v mountpoint="$mountpoint" '
    /^[[:space:]]*#/ || NF < 2 { next }
    $2 == mountpoint {
      print $1
      exit
    }
  ' "$ROOT_DIR/etc/fstab")"
  if [ "$actual" != "$expected" ]; then
    printf '[artemis-build] validation failed: fstab source for %s is %s, expected %s\n' "$mountpoint" "${actual:-missing}" "$expected" >&2
    failures=$((failures + 1))
  fi
}

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
validate_user_name "$IMAGE_USER"
validate_audio_codec_name "$AUDIO_CODEC"
validate_display_type "$DISPLAY_TYPE"
validate_abs_path "$ARTEMIS_DATA_ROOT"
case "$RT_KERNEL" in
  0|1) ;;
  *) die "ARTEMIS_RT_KERNEL must be 0 or 1" ;;
esac
case "$READONLY_ROOT" in
  0|1) ;;
  *) die "ARTEMIS_READONLY_ROOT must be 0 or 1" ;;
esac
case "$ENABLE_GITHUB_SSH" in
  0|1) ;;
  *) die "ARTEMIS_ENABLE_GITHUB_SSH must be 0 or 1" ;;
esac
case "$GITHUB_SSH_KEY_COUNT" in
  ''|*[!0-9]*) die "ARTEMIS_GITHUB_SSH_KEY_COUNT must be a non-negative integer" ;;
esac
case "$AB_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_LAYOUT must be 0 or 1" ;;
esac
case "$AB_BOOT_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_BOOT_LAYOUT must be 0 or 1" ;;
esac
if [ "$AB_LAYOUT" = "1" ]; then
  case "$RAUC_ROOTFS_0_DEVICE:$RAUC_ROOTFS_1_DEVICE" in
    /dev/disk/by-partuuid/*:/dev/disk/by-partuuid/*) ;;
    *)
      printf '[artemis-build] validation failed: A/B layout requires RAUC slot devices to use generated PARTUUID paths\n' >&2
      failures=$((failures + 1))
      ;;
  esac
fi
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  case "$BOOTSEL_DEVICE:$RAUC_BOOTFS_0_DEVICE:$RAUC_BOOTFS_1_DEVICE" in
    /dev/disk/by-partuuid/*:/dev/disk/by-partuuid/*:/dev/disk/by-partuuid/*) ;;
    *)
      printf '[artemis-build] validation failed: full A/B boot layout requires selector and bootfs devices to use generated PARTUUID paths\n' >&2
      failures=$((failures + 1))
      ;;
  esac
fi

check test -f "$BOOT_DIR/config.txt"
check test -f "$BOOT_DIR/cmdline.txt"
check_owner_group "$ROOT_DIR/etc" "0:0"
check_owner_group "$ROOT_DIR/usr" "0:0"
check_file_mode "$ROOT_DIR/etc" 755
check_file_mode "$ROOT_DIR/usr" 755
DISPLAY_SUFFIX=""
[ "$DISPLAY_TYPE" = "B" ] && DISPLAY_SUFFIX="B"
check_file_contains "$BOOT_DIR/config.txt" "dtoverlay=vc4-kms-dsi-waveshare-panel,6_25_inch${DISPLAY_SUFFIX},dsi0"
check_file_contains "$BOOT_DIR/config.txt" "dtoverlay=dwc2,dr_mode=peripheral"
if grep -Eq '^[[:space:]]*dtoverlay=dwc2,dr_mode=host([[:space:]]|$)' "$BOOT_DIR/config.txt"; then
  printf '[artemis-build] validation failed: config.txt enables conflicting DWC2 host mode\n' >&2
  failures=$((failures + 1))
fi
check_file_contains "$BOOT_DIR/config.txt" "dtoverlay=uart0-pi5"
check_file_contains "$BOOT_DIR/config.txt" "dtparam=i2c_arm=on"
check_file_contains "$BOOT_DIR/config.txt" "uart_2ndstage=0"
if grep -Eq '^[[:space:]]*(dtdebug|uart_2ndstage)[[:space:]]*=[[:space:]]*1([[:space:]#]|$)' "$BOOT_DIR/config.txt"; then
  printf '[artemis-build] validation failed: firmware debug output is enabled in config.txt\n' >&2
  failures=$((failures + 1))
fi
for splash_token in \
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
  check_cmdline_has_token "$splash_token"
done
check_cmdline_lacks_token nosplash
check_cmdline_lacks_token plymouth.enable=0
for debug_token in debug ignore_loglevel earlycon initcall_debug keep_bootcon systemd.log_level=debug systemd.log_target=console rd.systemd.log_target=console; do
  check_cmdline_lacks_token "$debug_token"
done
if tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -Eq '^(earlycon|earlyprintk)(=|$)'; then
  printf '[artemis-build] validation failed: early kernel console output is enabled in cmdline.txt\n' >&2
  failures=$((failures + 1))
fi
console_token_count="$(tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -c '^console=' || true)"
if [ "$console_token_count" -ne 1 ]; then
  printf '[artemis-build] validation failed: cmdline.txt has %s console targets, expected only console=tty3\n' "$console_token_count" >&2
  failures=$((failures + 1))
fi
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  check_file_contains "$BOOT_DIR/config.txt" "[boot_partition=2]"
  check_file_contains "$BOOT_DIR/config.txt" "cmdline=cmdline.rootfs.0.txt"
  check_file_contains "$BOOT_DIR/config.txt" "[boot_partition=3]"
  check_file_contains "$BOOT_DIR/config.txt" "cmdline=cmdline.rootfs.1.txt"
  check_file_contains "$BOOT_DIR/cmdline.rootfs.0.txt" "rauc.slot=rootfs.0"
  check_file_contains "$BOOT_DIR/cmdline.rootfs.1.txt" "rauc.slot=rootfs.1"
  check_file_contains "$BOOT_DIR/cmdline.rootfs.0.txt" "root=PARTUUID="
  check_file_contains "$BOOT_DIR/cmdline.rootfs.1.txt" "root=PARTUUID="
  if [ -n "$SELECTOR_DIR" ] && [ -d "$SELECTOR_DIR" ]; then
    check_file_contains "$SELECTOR_DIR/autoboot.txt" "tryboot_a_b=1"
    check_file_contains "$SELECTOR_DIR/autoboot.txt" "boot_partition=2"
    check_file_contains "$SELECTOR_DIR/autoboot.txt" "boot_partition=3"
  else
    printf '[artemis-build] validation failed: selector partition is not mounted for full A/B boot validation\n' >&2
    failures=$((failures + 1))
  fi
fi
check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-i2c.conf" "i2c-dev"
check test -x "$ROOT_DIR/usr/sbin/i2cdetect"
check test -x "$ROOT_DIR/usr/sbin/i2cset"
check test -x "$ROOT_DIR/usr/sbin/i2cget"
check_user_in_group "$IMAGE_USER" i2c

if [ "$RT_KERNEL" = "1" ] || [ -n "$REQUESTED_KERNEL_RELEASE" ]; then
  PINNED_KERNEL_RELEASE="$(select_kernel_release "$ROOT_DIR" "$REQUESTED_KERNEL_RELEASE")"
  check_file_contains "$BOOT_DIR/config.txt" "kernel=vmlinuz-$PINNED_KERNEL_RELEASE"
  check_file_contains "$BOOT_DIR/config.txt" "initramfs initrd.img-$PINNED_KERNEL_RELEASE followkernel"
  check test -f "$BOOT_DIR/vmlinuz-$PINNED_KERNEL_RELEASE"
  check test -f "$BOOT_DIR/initrd.img-$PINNED_KERNEL_RELEASE"
  check test -d "$ROOT_DIR/lib/modules/$PINNED_KERNEL_RELEASE"
fi

if [ "$RT_KERNEL" = "1" ]; then
  case "$PINNED_KERNEL_RELEASE" in
    *rpi-v8-rt*) ;;
    *)
      printf '[artemis-build] validation failed: PREEMPT_RT image selected non-RT kernel release %s\n' "$PINNED_KERNEL_RELEASE" >&2
      failures=$((failures + 1))
      ;;
  esac
  check_file_contains "$ROOT_DIR/boot/config-$PINNED_KERNEL_RELEASE" "CONFIG_PREEMPT_RT=y"
  if ! tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -qxF threadirqs; then
    printf '[artemis-build] validation failed: PREEMPT_RT image kernel command line lacks threadirqs\n' >&2
    failures=$((failures + 1))
  fi
elif tr ' ' '\n' < "$BOOT_DIR/cmdline.txt" | grep -qxF threadirqs; then
  printf '[artemis-build] validation failed: non-RT image kernel command line contains threadirqs\n' >&2
  failures=$((failures + 1))
fi

case "$AUDIO_CODEC" in
  pcm3060)
    if [ -n "$PINNED_KERNEL_RELEASE" ]; then
      KERNEL_RELEASE="$PINNED_KERNEL_RELEASE"
    else
      KERNEL_RELEASE="$(select_kernel_release "$ROOT_DIR" "$REQUESTED_KERNEL_RELEASE")"
    fi
    check_file_contains "$BOOT_DIR/config.txt" "gpio=4=a0,np"
    check_file_contains "$BOOT_DIR/config.txt" "dtoverlay=artemis-pcm3060"
    check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_PLAYBACK_DEVICE=hw:PCM3060,0"
    check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_CAPTURE_DEVICE=hw:PCM3060,1"
    if grep -qF "dtoverlay=artemis-cs4282p" "$BOOT_DIR/config.txt"; then
      printf '[artemis-build] validation failed: CS4282P overlay present with ARTEMIS_AUDIO_CODEC=pcm3060\n' >&2
      failures=$((failures + 1))
    fi
    check test -f "$BOOT_DIR/overlays/artemis-pcm3060.dtbo"
    check test -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/updates/snd-soc-artemis-pcm3060.ko.xz"
    check test -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/updates/snd-soc-pcm3060.ko.xz"
    check test -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/updates/snd-soc-pcm3060-i2c.ko.xz"
    if [ -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" ]; then
      check_file_contains "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" "updates/snd-soc-artemis-pcm3060.ko.xz"
      check_file_contains "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" "updates/snd-soc-pcm3060.ko.xz"
      check_file_contains "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" "updates/snd-soc-pcm3060-i2c.ko.xz"
    fi
    ;;
  cs4282p)
    if [ -n "$PINNED_KERNEL_RELEASE" ]; then
      KERNEL_RELEASE="$PINNED_KERNEL_RELEASE"
    else
      KERNEL_RELEASE="$(select_kernel_release "$ROOT_DIR" "$REQUESTED_KERNEL_RELEASE")"
    fi
    check_file_contains "$BOOT_DIR/config.txt" "dtoverlay=artemis-cs4282p"
    check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_PLAYBACK_DEVICE=hw:CS4282P,0"
    check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_CAPTURE_DEVICE=hw:CS4282P,0"
    check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_SAMPLE_RATE=48000"
    if grep -qF "dtoverlay=artemis-pcm3060" "$BOOT_DIR/config.txt"; then
      printf '[artemis-build] validation failed: PCM3060 overlay present with ARTEMIS_AUDIO_CODEC=cs4282p\n' >&2
      failures=$((failures + 1))
    fi
    check test -f "$BOOT_DIR/overlays/artemis-cs4282p.dtbo"
    check test -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/updates/snd-soc-artemis-cs4282p.ko.xz"
    check test -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/updates/snd-soc-cs530x.ko.xz"
    check test -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/updates/snd-soc-cs530x-i2c.ko.xz"
    if [ -f "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" ]; then
      check_file_contains "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" "updates/snd-soc-artemis-cs4282p.ko.xz"
      check_file_contains "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" "updates/snd-soc-cs530x.ko.xz"
      check_file_contains "$ROOT_DIR/lib/modules/$KERNEL_RELEASE/modules.dep" "updates/snd-soc-cs530x-i2c.ko.xz"
    fi
    ;;
  none)
    if grep -qF "dtoverlay=artemis-pcm3060" "$BOOT_DIR/config.txt"; then
      printf '[artemis-build] validation failed: PCM3060 overlay present with ARTEMIS_AUDIO_CODEC=none\n' >&2
      failures=$((failures + 1))
    fi
    if grep -qF "dtoverlay=artemis-cs4282p" "$BOOT_DIR/config.txt"; then
      printf '[artemis-build] validation failed: CS4282P overlay present with ARTEMIS_AUDIO_CODEC=none\n' >&2
      failures=$((failures + 1))
    fi
    ;;
  *)
    warn "no codec-specific validation checks for ARTEMIS_AUDIO_CODEC=$AUDIO_CODEC"
    ;;
esac

if grep -Eq '(^|[[:space:]])console=(serial0|ttyAMA0|ttyS0),115200([[:space:]]|$)' "$BOOT_DIR/cmdline.txt"; then
  printf '[artemis-build] validation failed: serial console still present in cmdline.txt\n' >&2
  failures=$((failures + 1))
fi

if grep -Eq '(^|[[:space:]])console=tty1([[:space:]]|$)' "$BOOT_DIR/cmdline.txt"; then
  printf '[artemis-build] validation failed: tty1 console still present in cmdline.txt\n' >&2
  failures=$((failures + 1))
fi

check test -f "$BOOT_DIR/ssh"
check test -f "$ROOT_DIR/etc/hostname"
check test -d "$ROOT_DIR$IMAGE_HOME/artemis-os"
check test -x "$ROOT_DIR$APP_ROOT/update.sh"
check test -L "$ROOT_DIR$IMAGE_HOME/houston"
check test -L "$ROOT_DIR$IMAGE_HOME/launchpad"
check test -L "$ROOT_DIR$IMAGE_HOME/artemis-fw"
check test -L "$ROOT_DIR$IMAGE_HOME/groovebox"
check test -x "$ROOT_DIR$APP_ROOT/src/groovebox/main.sh"
for retired in "$APP_ROOT"/src/launchpad/{services/artemis-btmidi,bin/{install-btmidi,btmidi-control}.sh} \
  /usr/local/sbin/artemis-btmidi-control /etc/{systemd/system/artemis-btmidi.service,sudoers.d/artemis-btmidi}; do
  check test ! -e "$ROOT_DIR$retired"
done
for unit in bluetooth.service dbus-org.bluez.service hciuart.service bthelper@.service; do
  check test "$(readlink "$ROOT_DIR/etc/systemd/system/$unit")" = /dev/null
done
check test -x "$ROOT_DIR$APP_ROOT/src/waveforms/spectrum/bin/Artemis Spectrum"
check test ! -e "$ROOT_DIR$APP_ROOT/src/btmidi"
check test ! -e "$ROOT_DIR$APP_ROOT/.git/modules/src/btmidi"
check test ! -e "$ROOT_DIR$APP_ROOT/.git/modules/src/houston/modules/plugins/btmidi"
check test -f "$ROOT_DIR$APP_ROOT/src/midi-library/data/mapping.json"
check test -f "$ROOT_DIR$APP_ROOT/src/midi-library/data/all.json"
check test -d "$ROOT_DIR$APP_ROOT/src/groovebox/plugins/recorder8"
check test -d "$ROOT_DIR$APP_ROOT/src/groovebox/plugins/sequencer8"
check test ! -e "$ROOT_DIR$APP_ROOT/src/groovebox/third_party"
check test ! -e "$ROOT_DIR$APP_ROOT/.git/modules/src/groovebox/modules/third_party/surge-xt"
check test ! -e "$ROOT_DIR$APP_ROOT/src/juce"
check test -f "$ROOT_DIR/etc/artemis/groovebox-audio.env"
if grep -qxF 'installed=1' "$ROOT_DIR/etc/artemis/groovebox-audio.env"; then
  check test -x "$ROOT_DIR/usr/bin/recorder8"
  check test -x "$ROOT_DIR/usr/bin/sequencer8"
fi
check test -f "$ROOT_DIR/etc/artemis/juce-services.env"
if grep -qxF 'format=artemis-juce-services-v1' "$ROOT_DIR/etc/artemis/juce-services.env"; then
  check test -x "$ROOT_DIR$APP_ROOT/src/houston/plugins/tuner/bin/houston_tuner_service"
  check test -x "$ROOT_DIR$APP_ROOT/src/houston/plugins/meter/bin/houston_meter_service"
  check test -x "$ROOT_DIR$APP_ROOT/src/waveforms/spectrum/bin/Artemis Spectrum"
fi
check test -f "$ROOT_DIR/etc/artemis/surge.env"
if [ "$SURGE_OPTIONAL" = 0 ]; then
  check grep -qxF 'installed=1' "$ROOT_DIR/etc/artemis/surge.env"
fi
if grep -qxF 'installed=1' "$ROOT_DIR/etc/artemis/surge.env"; then
  check test -x "$ROOT_DIR/usr/bin/surge-xt"
  check test -x "$ROOT_DIR/usr/bin/groovebox-jack"
  check test -d "$ROOT_DIR/usr/share/surge-xt"
  check test -f "$ROOT_DIR/etc/profile.d/artemis-groovebox-surge.sh"
  check test -f "$ROOT_DIR/etc/environment.d/90-artemis-groovebox.conf"
  check_file_contains "$ROOT_DIR/etc/profile.d/artemis-groovebox-surge.sh" "GROOVEBOX_AUTO_BUILD_SURGE=0"
  installed_surge_package="$("$CHROOT" "$ROOT_DIR" dpkg-query -W -f='${db:Status-Abbrev} ${Version}\n' artemis-surge-xt 2>/dev/null || true)"
  case "$installed_surge_package" in
    'ii '* ) ;;
    *)
      printf '[artemis-build] validation failed: artemis-surge-xt package is not fully installed (%s)\n' \
        "${installed_surge_package:-missing}" >&2
      failures=$((failures + 1))
      ;;
  esac
fi
check test ! -e "$ROOT_DIR/tmp/artemis-surge-xt.deb"
image_user_owner="$(stat -c '%u:%g' "$ROOT_DIR$IMAGE_HOME" 2>/dev/null || true)"
check test "$ENABLE_GITHUB_SSH" = "0"
for repository in "" /src/houston /src/launchpad /src/artemis-fw /src/groovebox; do
  check test ! -e "$ROOT_DIR$APP_ROOT$repository/.git"
done
check "$SCRIPT_DIR/assert_no_github_credentials.sh" "$ROOT_DIR"
check test -x "$ROOT_DIR/usr/local/sbin/artemis-ssh-identity"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-ssh-access-prepare.service" "ExecStart=/usr/local/sbin/artemis-ssh-identity"
for kind in ed25519 ecdsa rsa; do
  check_file_contains "$ROOT_DIR/etc/ssh/sshd_config.d/01-artemis-host.conf" "HostKey /data/system/ssh/ssh_host_${kind}_key"
done
check test ! -L "$ROOT_DIR/etc/machine-id"
check grep -Fxq uninitialized "$ROOT_DIR/etc/machine-id"
check test "$(readlink "$ROOT_DIR/var/lib/dbus/machine-id" || true)" = /etc/machine-id
for unit in regenerate_ssh_host_keys.service sshd-keygen.service; do
  check_symlink_target "$ROOT_DIR/etc/systemd/system/$unit" /dev/null
done
check test ! -e "$ROOT_DIR$APP_ROOT/src/guitarix"
check test ! -e "$ROOT_DIR$APP_ROOT/.git/modules/src/guitarix"
check test ! -e "$ROOT_DIR/tmp/artemis-guitarix.deb"
if [ "${ARTEMIS_AUTO_STORAGE:-0}" = 1 ]; then
  check python3 -B "$SCRIPT_DIR/../storage/factory.py" validate "$ROOT_DIR" "$ARTEMIS_FACTORY_DISK"
  # Fully sized and legacy cards rely on the normal pre-mount filesystem check.
  check awk '$1 == "LABEL=ARTEMIS-DATA" && $2 == "/data" && $3 == "ext4" && $6 == 2 { ok=1 } END { exit !ok }' "$ROOT_DIR/etc/fstab"
  check test -x "$ROOT_DIR/usr/local/lib/artemis/provision.py"
  check test -x "$ROOT_DIR/etc/initramfs-tools/scripts/local-premount/artemis-storage"
  check_symlink_target "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-storage.service" "../artemis-storage.service"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-storage.service" "ExecStart=/usr/local/lib/artemis/provision.py"
  for unit in artemis-kiosk artemis-usb-transfer; do
    check_file_contains "$ROOT_DIR/etc/systemd/system/$unit.service.d/storage.conf" "Requires=artemis-storage.service"
  done
  check cmp "$ROOT_DIR/boot/initrd.img-$PINNED_KERNEL_RELEASE" "$BOOT_DIR/initrd.img-$PINNED_KERNEL_RELEASE"
  initrd_files="$("$CHROOT" "$ROOT_DIR" lsinitramfs "/boot/initrd.img-$PINNED_KERNEL_RELEASE")"
  for asset in scripts/local-premount/artemis-storage etc/artemis/storage.json etc/artemis/storage-epoch usr/local/lib/artemis/storage.py \
               usr/bin/python3 usr/sbin/blkid usr/sbin/e2fsck usr/sbin/resize2fs usr/bin/udevadm; do
    check grep -Fxq "$asset" <<<"$initrd_files"
  done
fi
check test -f "$ROOT_DIR/etc/initramfs-tools/conf.d/zzzz-artemis-rootfs"
check_file_contains "$ROOT_DIR/etc/initramfs-tools/conf.d/zzzz-artemis-rootfs" "MODULES=most"
check_file_mode "$ROOT_DIR/etc/initramfs-tools/conf.d/zzzz-artemis-rootfs" 644
check test -x "$ROOT_DIR$APP_ROOT/src/artemis-fw/main.sh"
check test -x "$ROOT_DIR$APP_ROOT/src/artemis-fw/tools/flash.sh"
firmware_image="$ROOT_DIR$APP_ROOT/src/artemis-fw/stm32cube/artemis-fw/images/artemis-fw_1_0.bin"
check test -f "$firmware_image"
check test -s "$firmware_image"
check test ! -L "$firmware_image"
check test -x "$ROOT_DIR/usr/local/bin/artemis_rotate_wayland"
check test -x "$ROOT_DIR/usr/local/bin/artemis_configure_labwc_touch"
check test -x "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland"
check test -x "$ROOT_DIR$APP_ROOT/src/launchpad/start_recovery_terminal.sh"
check test -x "$ROOT_DIR$APP_ROOT/src/launchpad/run_recovery.sh"
check test -x "$ROOT_DIR$APP_ROOT/src/launchpad/recovery/recovery_terminal.py"
check test -f "$ROOT_DIR$APP_ROOT/src/launchpad/recovery/system_keyboard.py"
check test -f "$ROOT_DIR$APP_ROOT/src/launchpad/recovery/with_keyboard.sh"
check test -x "$ROOT_DIR/usr/local/bin/artemis_profile_persistence"
check test -x "$ROOT_DIR/usr/local/bin/artemis_power_button"
check test -x "$ROOT_DIR/usr/bin/rauc"
check test -x "$ROOT_DIR/usr/bin/fdtget"
check test -x "$ROOT_DIR/usr/sbin/mkfs.vfat"
check test -x "$ROOT_DIR/usr/sbin/mkfs.exfat"
check test -x "$ROOT_DIR/usr/sbin/fsck.exfat"
check test -x "$ROOT_DIR/usr/bin/flock"
check test -x "$ROOT_DIR/usr/bin/vcmailbox"
check test -x "$ROOT_DIR/usr/bin/apulse"
check test -x "$ROOT_DIR/usr/bin/wtype"
check "$CHROOT" "$ROOT_DIR" /usr/bin/python3 -c \
  'import tkinter, gi; gi.require_version("Gtk", "3.0"); gi.require_version("GtkLayerShell", "0.1"); gi.require_version("Vte", "2.91"); from gi.repository import Gtk, GtkLayerShell, Vte'
check test -x "$ROOT_DIR/usr/bin/guitarix"
check test -f "$ROOT_DIR/etc/artemis/guitarix-source-version"
check_file_contains "$ROOT_DIR/etc/artemis/guitarix-source-version" "version=$GUITARIX_VERSION"
check_file_contains "$ROOT_DIR/etc/artemis/guitarix-source-version" "source=src/guitarix"
check_file_contains "$ROOT_DIR/etc/artemis/guitarix-source-version" "install=deb"
check_file_contains "$ROOT_DIR/etc/artemis/guitarix-source-version" "package=artemis-guitarix"
check test -f "$ROOT_DIR/etc/artemis/guitarix-package.sha256"
if ! grep -Eq '^[0-9a-f]{64}  artemis-guitarix\.deb$' "$ROOT_DIR/etc/artemis/guitarix-package.sha256"; then
  printf '[artemis-build] validation failed: Guitarix package checksum marker is invalid\n' >&2
  failures=$((failures + 1))
fi
installed_guitarix_package="$("$CHROOT" "$ROOT_DIR" dpkg-query -W -f='${db:Status-Abbrev} ${Version}\n' artemis-guitarix 2>/dev/null || true)"
case "$installed_guitarix_package" in
  'ii '* ) ;;
  *)
    printf '[artemis-build] validation failed: artemis-guitarix package is not fully installed (%s)\n' \
      "${installed_guitarix_package:-missing}" >&2
    failures=$((failures + 1))
    ;;
esac
if ! guitarix_version_output="$("$CHROOT" "$ROOT_DIR" /usr/bin/guitarix --nogui --version 2>&1)"; then
  printf '%s\n' "$guitarix_version_output" >&2
  printf '[artemis-build] validation failed: guitarix --version could not run\n' >&2
  failures=$((failures + 1))
elif ! printf '%s\n' "$guitarix_version_output" | grep -Fq "$GUITARIX_VERSION"; then
  printf '[artemis-build] validation failed: guitarix --version does not report %s\n' "$GUITARIX_VERSION" >&2
  failures=$((failures + 1))
fi
if ! guitarix_ldd_output="$("$CHROOT" "$ROOT_DIR" ldd /usr/bin/guitarix 2>&1)"; then
  printf '[artemis-build] validation failed: ldd could not inspect Guitarix\n' >&2
  failures=$((failures + 1))
elif [ -z "$guitarix_ldd_output" ] || printf '%s\n' "$guitarix_ldd_output" | grep -Fq 'not found'; then
  printf '[artemis-build] validation failed: Guitarix has unresolved shared-library dependencies\n' >&2
  failures=$((failures + 1))
fi
check test -x "$ROOT_DIR/usr/bin/jack_connect"
check test -x "$ROOT_DIR/usr/bin/jack_disconnect"
check test -x "$ROOT_DIR/usr/bin/jack_lsp"
check test -x "$ROOT_DIR/usr/bin/jack_bufsize"
if [ -z "$(find "$ROOT_DIR/usr/lib" -path '*/alsa-lib/libasound_module_pcm_jack.so' -type f -print -quit 2>/dev/null)" ]; then
  printf '[artemis-build] validation failed: ALSA JACK PCM plugin is missing\n' >&2
  failures=$((failures + 1))
fi
check test -f "$ROOT_DIR/etc/artemis/kiosk.env"
check test -f "$ROOT_DIR/etc/artemis/audio.env"
check test -f "$ROOT_DIR/etc/artemis/labwc.env"
check_file_mode "$ROOT_DIR/etc/artemis/audio.env" 644
check test -x "$ROOT_DIR/usr/local/bin/artemis_prepare_audio_buffer"
check_file_mode "$ROOT_DIR/etc/systemd/system/artemis-audio-buffer.service" 644
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_JACK_BUFFER_FILE=$ARTEMIS_DATA_ROOT/config/jack-buffer-size"
for buffer_consumer in artemis-jack.service artemis-guitarix@.service; do
  check_file_contains "$ROOT_DIR/etc/systemd/system/$buffer_consumer" "EnvironmentFile=/run/artemis-audio/buffer.env"
done
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" "EnvironmentFile=-/run/artemis-audio/buffer.env"
check_file_mode "$ROOT_DIR/etc/artemis/labwc.env" 644
check_file_contains "$ROOT_DIR/etc/artemis/labwc.env" \
  "ARTEMIS_LABWC_PACKAGE_VERSION=$LABWC_PACKAGE_VERSION"
check_file_contains "$ROOT_DIR/etc/artemis/labwc.env" \
  "ARTEMIS_LABWC_SOURCE_COMMIT=$ARTEMIS_LOCK_LABWC_COMMIT"
check_file_contains "$ROOT_DIR/etc/artemis/labwc.env" \
  "ARTEMIS_LABWC_PATCH_SHA256=$ARTEMIS_LOCK_LABWC_PATCH_SHA256"
check_file_contains "$ROOT_DIR/etc/artemis/labwc.env" \
  "ARTEMIS_LABWC_CURSOR_POLICY=always-disabled"
labwc_probe_output="$("$CHROOT" "$ROOT_DIR" /usr/bin/labwc --artemis-no-cursor-check 2>&1 || true)"
if [ "$labwc_probe_output" != "artemis-no-cursor-supported" ]; then
  printf '[artemis-build] validation failed: installed labwc does not prove Artemis cursor suppression support\n' >&2
  failures=$((failures + 1))
fi
installed_labwc_version="$("$CHROOT" "$ROOT_DIR" dpkg-query -W '-f=${Version}' labwc 2>/dev/null || true)"
if [ "$installed_labwc_version" != "$LABWC_PACKAGE_VERSION" ]; then
  printf '[artemis-build] validation failed: installed labwc version is %s, expected %s\n' \
    "${installed_labwc_version:-missing}" "$LABWC_PACKAGE_VERSION" >&2
  failures=$((failures + 1))
fi
check_owner_group "$ROOT_DIR/etc/artemis" "0:0"
check_file_mode "$ROOT_DIR/etc/artemis" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_rotate_wayland" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_configure_labwc_touch" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_wayland_splash" 755
check_file_mode "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" 755
check_file_contains "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" \
  "artemis-launchpad-recovery"
check_file_contains "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" \
  "while true; do"
check_file_contains "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" \
  "kiosk exited with status"
check_file_contains "$ROOT_DIR/usr/local/bin/start_artemis_launchpad_wayland" \
  "start_recovery_terminal.sh"
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_profile_persistence" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_power_button" 755
check_owner_group "$ROOT_DIR/usr/local/bin/artemis_power_button" "0:0"
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_configure_audio_codec" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_audit_audio_irq" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_jack_server" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_jack_healthcheck" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_set_performance_governor" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_guitarix_server" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_guitarix_healthcheck" 755
check_file_mode "$ROOT_DIR/usr/local/bin/artemis_prepare_guitarix_state" 755
check_file_mode "$ROOT_DIR/usr/local/sbin/artemis_prepare_wayland_splash" 755
check_file_mode "$ROOT_DIR/usr/local/sbin/artemis_splash_handoff" 755
check test -f "$ROOT_DIR/usr/share/plymouth/themes/artemis/artemis.plymouth"
check test -f "$ROOT_DIR/usr/share/plymouth/themes/artemis/artemis.script"
check test -f "$ROOT_DIR/usr/share/plymouth/themes/artemis/splash_screen.png"
check test -f "$ROOT_DIR/usr/share/artemis/splash_screen.png"
check_file_contains "$ROOT_DIR/usr/share/plymouth/themes/artemis/artemis.plymouth" "ModuleName=script"
check_file_contains "$ROOT_DIR/usr/share/plymouth/themes/artemis/artemis.script" 'Image("splash_screen.png")'
check_file_contains "$ROOT_DIR/etc/plymouth/plymouthd.conf" "Theme=artemis"
if [ -f "$SPLASH_IMAGE" ]; then
  check cmp -s "$SPLASH_IMAGE" "$ROOT_DIR/usr/share/plymouth/themes/artemis/splash_screen.png"
fi
if [ -f "$WAYLAND_SPLASH_IMAGE" ]; then
  check cmp -s "$WAYLAND_SPLASH_IMAGE" "$ROOT_DIR/usr/share/artemis/splash_screen.png"
fi
check_file_contains "$ROOT_DIR/var/lib/NetworkManager/NetworkManager.state" "WirelessEnabled=true"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_PREEMPT_RT_EXPECTED=$RT_KERNEL"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_GUITARIX_EXECUTABLE=/usr/bin/guitarix"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_NAM_REFERENCE_LEVEL_DBU="
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_AUDIO_IRQ_POLICY=audit-only"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN="
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_REALTIME=1"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_REALTIME_PRIORITY=80"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_NO_START_SERVER=1"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_NO_AUDIO_RESERVATION=1"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_SAMPLE_RATE=48000"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" \
  "JACK_FRAMES_PER_PERIOD=$EXPECTED_JACK_FRAMES"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "JACK_PERIODS=$EXPECTED_JACK_PERIODS"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "HOUSTON_JACK_LOG=/run/artemis/jackd.log"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "HOUSTON_GUITARIX_PORT_A=7000"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "HOUSTON_GUITARIX_PORT_B=7001"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "HOUSTON_GUITARIX_JACK_NAME_A=houston_vl1"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "HOUSTON_GUITARIX_JACK_NAME_B=houston_vl2"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "GUITARIX_JACK_CLIENT_MODE=multi-client"
if [ "$AUDIO_CODEC" = "none" ]; then
  check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_JACK_SERVICE_MANAGED=0"
  check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_GUITARIX_SERVICE_MANAGED=0"
else
  check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_JACK_SERVICE_MANAGED=1"
  check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_GUITARIX_SERVICE_MANAGED=1"
fi
check test ! -e "$ROOT_DIR/usr/local/sbin/artemis-audio-power"
check test ! -e "$ROOT_DIR/etc/sudoers.d/030-artemis-audio-power"
if grep -Eq '^(ARTEMIS_AUDIO_CODEC|JACK_[A-Z0-9_]+)=' "$ROOT_DIR/etc/artemis/kiosk.env"; then
  printf '[artemis-build] validation failed: kiosk.env duplicates managed audio configuration\n' >&2
  failures=$((failures + 1))
fi
check test -f "$ROOT_DIR/etc/rauc/keyring.pem"
check test -f "$ROOT_DIR/usr/share/artemis/release-notes.json"
check_file_mode "$ROOT_DIR/usr/share/artemis/release-notes.json" 644
check_file_contains "$ROOT_DIR/usr/share/artemis/release-notes.json" '"schema": 1'
check_file_contains "$ROOT_DIR/usr/share/artemis/release-notes.json" "\"version\": \"$RELEASE_NOTES_VERSION\""
check_file_contains "$ROOT_DIR/usr/share/artemis/release-notes.json" "\"build_id\": \"${ARTEMIS_BUILD_ID:-}\""
check_file_contains "$ROOT_DIR/usr/share/artemis/release-notes.json" '"changes": ['
check test -f "$ROOT_DIR/etc/rauc/system.conf"
check test -f "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf"
check test -f "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service"
for policy in "$ROOT_DIR/etc/chromium/policies/managed/artemis.json" "$ROOT_DIR/etc/opt/chrome/policies/managed/artemis.json"; do
  check_file_contains "$policy" '"PasswordManagerEnabled": false'
  check_file_contains "$policy" '"PromotionalTabsEnabled": false'
  check_file_contains "$policy" '"PromotionsEnabled": false'
done
check test -f "$ROOT_DIR/etc/systemd/system/artemis-splash-handoff.service"
check test -f "$ROOT_DIR/etc/systemd/system/artemis-audio-codec-init.service"
check test -f "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service"
check test -f "$ROOT_DIR/etc/systemd/system/artemis-power-button.service"
check test -f "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf"
check_file_mode "$ROOT_DIR/etc/systemd/system/artemis-power-button.service" 644
check_owner_group "$ROOT_DIR/etc/systemd/system/artemis-power-button.service" "0:0"
check_file_mode "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf" 644
check_owner_group "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf" "0:0"
check_file_mode "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" 644
check_owner_group "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" "0:0"
check test -f "$ROOT_DIR/etc/systemd/system/artemis-jack.service"
check test -f "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service"
check test ! -e "$ROOT_DIR/etc/artemis/artemis-guitarix-prepare.service.in"
check test ! -e "$ROOT_DIR/etc/systemd/system/artemis-guitarix-prepare.service"
check test -x "$ROOT_DIR/usr/local/bin/artemis_configure_audio_codec"
check test -x "$ROOT_DIR/usr/local/bin/artemis_audit_audio_irq"
check_owner_group "$ROOT_DIR/usr/local/bin/artemis_audit_audio_irq" "0:0"
check test -x "$ROOT_DIR/usr/local/bin/artemis_jack_server"
check test -x "$ROOT_DIR/usr/local/bin/artemis_jack_healthcheck"
check test -x "$ROOT_DIR/usr/local/bin/artemis_set_performance_governor"
check test -x "$ROOT_DIR/usr/local/bin/artemis_guitarix_server"
check test -x "$ROOT_DIR/usr/local/bin/artemis_guitarix_healthcheck"
check test -x "$ROOT_DIR/usr/local/bin/artemis_prepare_guitarix_state"
check_file_contains "$ROOT_DIR/usr/local/bin/artemis_guitarix_server" \
  'exec "$launcher" -N -K -p "$port" -n "$jack_name"'
check_symlink_target \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-audio-codec-init.service" \
  "../artemis-audio-codec-init.service"
check_symlink_target \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-audio-irq-audit.service" \
  "../artemis-audio-irq-audit.service"
check_symlink_target \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-power-button.service" \
  "../artemis-power-button.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-power-button.service" \
  "ExecStart=/usr/local/bin/artemis_power_button --hold-seconds 3"
check_file_contains "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf" \
  "HandlePowerKey=ignore"
check_file_contains "$ROOT_DIR/etc/systemd/logind.conf.d/90-artemis-power-button.conf" \
  "HandlePowerKeyLongPress=ignore"
check_symlink_target \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-jack.service" \
  "../artemis-jack.service"
check_symlink_target \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-guitarix@vl1.service" \
  "../artemis-guitarix@.service"
check_symlink_target \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-guitarix@vl2.service" \
  "../artemis-guitarix@.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-codec-init.service" \
  "ExecStart=/usr/local/bin/artemis_configure_audio_codec"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-codec-init.service" \
  "EnvironmentFile=/etc/artemis/audio.env"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-codec-init.service" \
  "Before=artemis-audio-irq-audit.service artemis-jack.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "Requires=artemis-audio-codec-init.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "Before=artemis-jack.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "EnvironmentFile=/etc/artemis/audio.env"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "ExecStart=/usr/local/bin/artemis_audit_audio_irq"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "CPUSchedulingPolicy=other"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "RestrictRealtime=yes"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "CapabilityBoundingSet="
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "LimitRTPRIO=0"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "ProtectKernelTunables=yes"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-audio-irq-audit.service" \
  "ProtectSystem=strict"
if grep -Eq '(^|[^[:alnum:]_])(chrt|taskset|sched_setscheduler|sched_setaffinity)([^[:alnum:]_]|$)' \
  "$ROOT_DIR/usr/local/bin/artemis_audit_audio_irq"; then
  printf '[artemis-build] validation failed: audio IRQ audit contains scheduler mutation code\n' >&2
  failures=$((failures + 1))
fi
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "Requires=artemis-audio-codec-init.service artemis-audio-irq-audit.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "After=sound.target artemis-audio-codec-init.service artemis-audio-irq-audit.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "Wants=artemis-guitarix@vl1.service artemis-guitarix@vl2.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "EnvironmentFile=/etc/artemis/audio.env"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  'ExecCondition=/bin/sh -c '\''test "$$ARTEMIS_JACK_SERVICE_MANAGED" = 1'\'''
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "ExecStart=/usr/local/bin/artemis_jack_server"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  'ExecStartPost=/usr/local/bin/artemis_jack_healthcheck $MAINPID'
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "ExecStartPre=+/usr/local/bin/artemis_set_performance_governor"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" "LimitRTPRIO=80"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" "LimitMEMLOCK=infinity"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" "RuntimeDirectory=artemis"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "StandardOutput=journal"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "StandardError=journal"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "BindsTo=artemis-jack.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "Environment=ARTEMIS_GUITARIX_RUNTIME_ROOT=/run"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "Environment=XDG_CONFIG_HOME=/run/artemis-guitarix-%i/config"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "Environment=XDG_CACHE_HOME=/run/artemis-guitarix-%i/cache"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "Environment=XDG_STATE_HOME=/run/artemis-guitarix-%i/state"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "RuntimeDirectory=artemis-guitarix-%i"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "RuntimeDirectoryMode=0700"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "StandardOutput=journal"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  "StandardError=journal"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  'ExecCondition=/bin/sh -c '\''test "$$ARTEMIS_GUITARIX_SERVICE_MANAGED" = 1'\'''
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  'ExecStartPre=/usr/local/bin/artemis_prepare_guitarix_state %i'
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  'ExecStart=/usr/local/bin/artemis_guitarix_server %i'
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" \
  'ExecStartPost=/usr/local/bin/artemis_guitarix_healthcheck $MAINPID'
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" "CPUSchedulingPolicy=other"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" "LimitRTPRIO=79"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service" "LimitMEMLOCK=infinity"
if grep -Eq '(^|[[:space:]])chrt([[:space:]]|$)|CPUSchedulingPolicy=(fifo|rr)' \
  "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service"; then
  printf '[artemis-build] validation failed: Guitarix service applies process-wide real-time scheduling\n' >&2
  failures=$((failures + 1))
fi
if grep -qF 'artemis-guitarix-prepare.service' \
  "$ROOT_DIR/etc/systemd/system/artemis-jack.service" \
  "$ROOT_DIR/etc/systemd/system/artemis-guitarix@.service"; then
  printf '[artemis-build] validation failed: obsolete shared Guitarix preparation unit is referenced\n' >&2
  failures=$((failures + 1))
fi
check test -f "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/override.conf"
check test -f "$ROOT_DIR/etc/security/limits.d/artemis-audio.conf"
check test -f "$ROOT_DIR/usr/lib/systemd/system/rauc.service"
check_file_contains "$ROOT_DIR/etc/rauc/keyring.pem" "BEGIN CERTIFICATE"
if grep -q "PRIVATE KEY" "$ROOT_DIR/etc/rauc/keyring.pem" 2>/dev/null; then
  printf '[artemis-build] validation failed: /etc/rauc/keyring.pem contains private key material\n' >&2
  failures=$((failures + 1))
fi
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "compatible=$RAUC_COMPATIBLE"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "bootloader=$RAUC_BOOTLOADER"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "activate-installed=$RAUC_ACTIVATE_INSTALLED"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "data-directory=/data/rauc"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "bundle-formats=verity"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "path=/etc/rauc/keyring.pem"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "[slot.rootfs.0]"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "device=$RAUC_ROOTFS_0_DEVICE"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "[slot.rootfs.1]"
check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "device=$RAUC_ROOTFS_1_DEVICE"
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "[handlers]"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "bootloader-custom-backend=/usr/lib/rauc/artemis-rpi-firmware-boot"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "[slot.bootfs.0]"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "device=$RAUC_BOOTFS_0_DEVICE"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "parent=rootfs.0"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "[slot.bootfs.1]"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "device=$RAUC_BOOTFS_1_DEVICE"
  check_file_contains "$ROOT_DIR/etc/rauc/system.conf" "parent=rootfs.1"
  check test -f "$ROOT_DIR/etc/artemis/boot-ab.conf"
  check_file_contains "$ROOT_DIR/etc/artemis/boot-ab.conf" "BOOTSEL_DEVICE=$BOOTSEL_DEVICE"
  check_file_contains "$ROOT_DIR/etc/artemis/boot-ab.conf" "BOOTFS_0_DEVICE=$RAUC_BOOTFS_0_DEVICE"
  check_file_contains "$ROOT_DIR/etc/artemis/boot-ab.conf" "BOOTFS_1_DEVICE=$RAUC_BOOTFS_1_DEVICE"
  check test -x "$ROOT_DIR/usr/lib/rauc/artemis-rpi-firmware-boot"
  check test -x "$ROOT_DIR/usr/local/bin/artemis_mount_active_bootfs"
  check test -f "$ROOT_DIR/etc/systemd/system/artemis-bootfs.mount-active.service"
  check test -f "$ROOT_DIR/etc/systemd/system/artemis-rauc-mark-good.service"
  check test -x "$ROOT_DIR/usr/local/sbin/artemis_rauc_boot_health"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-rauc-mark-good.service" "ExecStart=/usr/local/sbin/artemis_rauc_boot_health"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-rauc-mark-good.service" "TimeoutStartSec=240"
  check test -f "$ROOT_DIR/etc/systemd/system.conf.d/90-artemis-watchdog.conf"
  check test -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-bootfs.mount-active.service"
  check test -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-rauc-mark-good.service"
fi
check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf" "dm_mod"
check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf" "dm_verity"
check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf" "nbd"
check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf" "loop"
check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf" "squashfs"
check_file_contains "$ROOT_DIR/etc/NetworkManager/conf.d/90-artemis-readonly-resolv.conf" "rc-manager=symlink"
check_symlink_target "$ROOT_DIR/etc/resolv.conf" "/run/NetworkManager/resolv.conf"
check_symlink_target "$ROOT_DIR/etc/systemd/system/dphys-swapfile.service" "/dev/null"
check test ! -e "$ROOT_DIR/var/swap"
check_file_contains "$ROOT_DIR/etc/sudoers.d/010-artemis-no-lecture" "Defaults lecture=never"
check test -f "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart"
check_file_mode "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart" 440
check_file_contains "$ROOT_DIR/etc/sudoers.d/040-artemis-kiosk-restart" \
  "$IMAGE_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart artemis-kiosk.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" "ExecStartPre=+/usr/bin/install"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" \
  "After=systemd-user-sessions.service plymouth-start.service"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" \
  "EnvironmentFile=-/etc/artemis/audio.env"
# A bounded, file-only boot snapshot may precede the UI; recoverable audio
# processes must still never gate it or stop it when audio fails.
if grep -qE '^(After|Requires|Wants)=.*(artemis-jack|artemis-guitarix@|artemis-audio-(codec|irq))|^Requires=.*artemis-audio-buffer' \
  "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service"; then
  printf '[artemis-build] validation failed: kiosk boot is coupled to recoverable audio services\n' >&2
  failures=$((failures + 1))
fi
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" \
  "EnvironmentFile=-/etc/artemis/kiosk.env"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" \
  "ExecStartPre=+/usr/local/sbin/artemis_prepare_wayland_splash $IMAGE_USER"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" \
  "ExecStartPre=/usr/bin/labwc --artemis-no-cursor-check"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" \
  "ExecStart=/usr/bin/dbus-run-session -- /usr/bin/labwc --artemis-no-cursor"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" "ConditionPathExists=!$ARTEMIS_DATA_ROOT/state/.skip-artemis-kiosk"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" "CPUSchedulingPolicy=other"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/override.conf" "LimitRTPRIO=79"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/override.conf" "LimitMEMLOCK=infinity"
check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/override.conf" "LimitNICE=0"
check_file_contains "$ROOT_DIR/etc/security/limits.d/artemis-audio.conf" "@audio"
check_file_contains "$ROOT_DIR/etc/security/limits.d/artemis-audio.conf" "$IMAGE_USER"
if grep -Eq 'rtprio|nice[[:space:]]+-' "$ROOT_DIR/etc/security/limits.d/artemis-audio.conf"; then
  printf '[artemis-build] validation failed: unsupervised processes retain scheduler privileges\n' >&2
  failures=$((failures + 1))
fi
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" "ARTEMIS_AUDIO_CODEC=$AUDIO_CODEC"
check_file_contains "$ROOT_DIR/etc/artemis/audio.env" \
  "ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN=$AUDIO_IRQ_AUDIT_PATTERN"
check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "PYTHONDONTWRITEBYTECODE=1"
check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" \
  "ARTEMIS_WAYLAND_TRANSFORM=$WAYLAND_TRANSFORM"
check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_WAYLAND_ROTATION=0"
check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "HOUSTON_WAYLAND_ROTATION=0"
check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" \
  "HOUSTON_NAM_COMPUTE_PROFILE=$NAM_COMPUTE_PROFILE"
check_cmdline_lacks_token resize

if [ "$READONLY_ROOT" = "1" ]; then
  check_cmdline_has_token ro
  check_cmdline_lacks_token rw
  check_fstab_root_has_option ro
  check_fstab_root_lacks_option rw
  check_file_contains "$ROOT_DIR/etc/fstab" "tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777"
  check_file_contains "$ROOT_DIR/etc/fstab" "tmpfs /var/tmp tmpfs rw,nosuid,nodev,mode=1777"
  check test -d "$ROOT_DIR/var/lib/systemd/linger"
  check_file_contains "$ROOT_DIR/etc/fstab" \
    "/data/system/systemd-linger /var/lib/systemd/linger none bind,x-systemd.requires-mounts-for=/data,x-systemd.requires=artemis-readonly-state.service"
  check test -x "$ROOT_DIR/usr/local/sbin/artemis_prepare_readonly_state"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-readonly-state.service" \
    "RequiresMountsFor=/data"
  check_file_contains "$ROOT_DIR/etc/systemd/system/systemd-logind.service.d/90-artemis-readonly-state.conf" \
    "RequiresMountsFor=/var/lib/systemd/linger"
  for unit in rpi-resize.service systemd-growfs-root.service sshswitch.service; do
    check test "$(readlink "$ROOT_DIR/etc/systemd/system/$unit")" = /dev/null
  done
else
  check_cmdline_has_token rw
  check_cmdline_lacks_token ro
  check_fstab_root_has_option rw
  check_fstab_root_lacks_option ro
fi
check_fstab_mount_source / /dev/root
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  if awk 'NF >= 2 && $2 == "/boot/firmware" { found = 1 } END { exit found ? 0 : 1 }' "$ROOT_DIR/etc/fstab"; then
    printf '[artemis-build] validation failed: full A/B boot layout must not use a static /boot/firmware fstab entry\n' >&2
    failures=$((failures + 1))
  fi
else
  check_fstab_mount_source /boot/firmware LABEL=bootfs
fi

if command -v mountpoint >/dev/null 2>&1 && mountpoint -q "$ROOT_DIR/data"; then
  check_file_mode "$ROOT_DIR/etc/fstab" 644
  check_file_contains "$ROOT_DIR/etc/fstab" "LABEL=ARTEMIS-DATA /data ext4"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/NetworkManager/system-connections /etc/NetworkManager/system-connections none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/NetworkManager/lib /var/lib/NetworkManager none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/bluetooth /var/lib/bluetooth none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/systemd-timesync /var/lib/systemd/timesync none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/cloud /var/lib/cloud none bind"
  if [ "${ARTEMIS_BUILD_PROFILE:-default}" = sd-production ]; then
    check "$SCRIPT_DIR/configure_sd_profile.py" "$ROOT_DIR" --check
    for name in btop wayvnc; do
      check test -s "$ROOT_DIR/usr/share/artemis/appman/$name.deb"
      check_file_mode "$ROOT_DIR/usr/share/artemis/appman/$name.deb" 644
      check_owner_group "$ROOT_DIR/usr/share/artemis/appman/$name.deb" "0:0"
    done
    check test -x "$ROOT_DIR/usr/bin/flatpak"
    check test -s "$ROOT_DIR$APP_ROOT/src/launchpad/appman/bin/package_policy.py"
  else
    check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/log /var/log none bind"
  fi
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/systemd-backlight /var/lib/systemd/backlight none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/systemd-timers /var/lib/systemd/timers none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/systemd-random-seed /var/lib/systemd/random-seed none bind"
  check_file_contains "$ROOT_DIR/etc/fstab" "/data/system/backups /var/backups none bind"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "ARTEMIS_STATE_DIR=$ARTEMIS_DATA_ROOT/state"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "ARTEMIS_LABWC_TOUCH_MOUSE_EMULATION=no"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "XDG_DATA_HOME=$ARTEMIS_DATA_ROOT/share"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "NPM_CONFIG_CACHE=$ARTEMIS_DATA_ROOT/cache/npm"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "PIP_CACHE_DIR=$ARTEMIS_DATA_ROOT/cache/pip"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_CHROMIUM_PROFILE_DIR=$ARTEMIS_DATA_ROOT/houston/data/launchpad/chromium-profile"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "HOUSTON_CHROMIUM_PROFILE_DIR=$ARTEMIS_DATA_ROOT/houston/data/houston-chromium-profile"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "HOUSTON_DATA_DIR=$ARTEMIS_DATA_ROOT/houston/data"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "GROOVEBOX_DATA_DIR=$ARTEMIS_DATA_ROOT/houston/data/groovebox"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "HOUSTON_BACKEND_LOG=$ARTEMIS_DATA_ROOT/houston/data/logs/houston/backend.log"
  check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/houston/data"
  check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/houston/data/launchpad/chromium-profile"
  check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/houston/data/houston-chromium-profile"
  check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/cache/npm"
  check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/cache/pip"
  check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/share"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "ARTEMIS_USER_FILES_ROOT=$ARTEMIS_DATA_ROOT/user-files"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_BROWSER_DOWNLOAD_ROOT=$ARTEMIS_DATA_ROOT/user-files"
  check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "HOUSTON_RECORDINGS_DIR=$ARTEMIS_DATA_ROOT/user-files/Recordings"
  check test -f "$ROOT_DIR$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/bash_history"
  check test -f "$ROOT_DIR$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/lesshst"
  check test -f "$ROOT_DIR$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/sudo_as_admin_successful"
  check_symlink_target "$ROOT_DIR$IMAGE_HOME/.bash_history" "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/bash_history"
  check_symlink_target "$ROOT_DIR$IMAGE_HOME/.lesshst" "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/lesshst"
  check_symlink_target "$ROOT_DIR$IMAGE_HOME/.sudo_as_admin_successful" "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/sudo_as_admin_successful"
  check test -x "$ROOT_DIR$ARTEMIS_DATA_ROOT/config/labwc/autostart"
  check_file_contains "$ROOT_DIR$ARTEMIS_DATA_ROOT/config/labwc/autostart" \
    "/usr/local/bin/artemis_rotate_wayland || true"
  check test -d "$ROOT_DIR/data/system/NetworkManager/system-connections"
  check test -d "$ROOT_DIR/data/system/NetworkManager/lib"
  check_file_contains "$ROOT_DIR/data/system/NetworkManager/lib/NetworkManager.state" "WirelessEnabled=true"
  check_file_mode "$ROOT_DIR/data/system/NetworkManager/system-connections" 700
  check_file_mode "$ROOT_DIR/data/system/NetworkManager/lib/NetworkManager.state" 644
  check test -d "$ROOT_DIR/data/system/cloud"
  check test -d "$ROOT_DIR/data/system/log"
  check test -d "$ROOT_DIR/data/system/systemd-backlight"
  check test -d "$ROOT_DIR/data/system/systemd-timers"
  check test -f "$ROOT_DIR/data/system/systemd-random-seed"
  check test -d "$ROOT_DIR/data/system/backups"
  if [ -n "$USB_TRANSFER_SIZE" ] && [ "$USB_TRANSFER_SIZE" != "0" ]; then
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "ARTEMIS_USB_TRANSFER_ENABLED=1"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files"
    check test -f "$ROOT_DIR/etc/artemis/usb-transfer.conf"
    check test -x "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer"
    check test -f "$ROOT_DIR/etc/systemd/system/artemis-usb-transfer.service"
    check test -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-usb-transfer.service"
    check_symlink_target "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-usb-transfer.service" "../artemis-usb-transfer.service"
    check test -f "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/usb-transfer.conf"
    check test -f "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf"
    check test -f "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer"
    check_file_mode "$ROOT_DIR$ARTEMIS_DATA_ROOT/usb" 700
    check_file_mode "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files" 755
    check_file_mode "$ROOT_DIR/etc/artemis/usb-transfer.conf" 644
    check_file_mode "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" 755
    check_file_mode "$ROOT_DIR/etc/systemd/system/artemis-usb-transfer.service" 644
    check_file_mode "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" 644
    check_file_mode "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" 440
    check_owner_group "$ROOT_DIR/etc/artemis/usb-transfer.conf" "0:0"
    if [ "${ARTEMIS_AUTO_STORAGE:-0}" = 1 ]; then
      check test -x "$ROOT_DIR/usr/sbin/mkfs.exfat"
      check test -x "$ROOT_DIR/usr/sbin/fsck.exfat"
    else
      expected_transfer_bytes="$(numfmt --from=iec "$USB_TRANSFER_SIZE" 2>/dev/null || numfmt --from=si "$USB_TRANSFER_SIZE")"
      check test -f "$ROOT_DIR$ARTEMIS_DATA_ROOT/usb/transfer.img"
      check_file_mode "$ROOT_DIR$ARTEMIS_DATA_ROOT/usb/transfer.img" 600
      check_owner_group "$ROOT_DIR$ARTEMIS_DATA_ROOT/usb/transfer.img" "0:0"
      if [ "$(stat -c '%s' "$ROOT_DIR$ARTEMIS_DATA_ROOT/usb/transfer.img" 2>/dev/null || true)" != "$expected_transfer_bytes" ]; then
        printf '[artemis-build] validation failed: USB transfer image size does not match %s\n' "$USB_TRANSFER_SIZE" >&2
        failures=$((failures + 1))
      fi
      if [ "$(blkid -p -s TYPE -o value "$ROOT_DIR$ARTEMIS_DATA_ROOT/usb/transfer.img" 2>/dev/null || true)" != "exfat" ]; then
        printf '[artemis-build] validation failed: USB transfer image is not exFAT\n' >&2
        failures=$((failures + 1))
      fi
    fi
    check_file_contains "$ROOT_DIR/etc/artemis/usb-transfer.conf" "BACKING_FILE=$ARTEMIS_DATA_ROOT/usb/transfer.img"
    check_file_contains "$ROOT_DIR/etc/artemis/usb-transfer.conf" "MOUNT_POINT=$ARTEMIS_DATA_ROOT/user-files"
    check_file_contains "$ROOT_DIR/etc/artemis/usb-transfer.conf" "USB_VENDOR_ID="
    check_file_contains "$ROOT_DIR/etc/artemis/usb-transfer.conf" "USB_PRODUCT_ID="
    check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-usb-transfer.service" "ExecStart=/usr/local/sbin/artemis-usb-transfer disable"
    check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-usb-transfer.service" "Before=artemis-kiosk.service"
    check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/usb-transfer.conf" "After=artemis-usb-transfer.service"
    check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" "dwc2"
    check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" "libcomposite"
    check_file_contains "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" "usb_f_mass_storage"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer status"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer enable"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer disable"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer install-update *.raucb"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer flash-firmware"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer flash-firmware-bin *"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer update-status"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer rauc-slot-status"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer storage-status"
    check_file_contains "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" "$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer reboot"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "ARTEMIS_USER_FILES_ROOT=$ARTEMIS_DATA_ROOT/user-files"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_USER_DOWNLOADS_DIR=$ARTEMIS_DATA_ROOT/user-files/Downloads"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_USER_RECORDINGS_DIR=$ARTEMIS_DATA_ROOT/user-files/Recordings"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_USER_UPDATES_DIR=$ARTEMIS_DATA_ROOT/user-files/Updates"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_USER_IMPORTS_DIR=$ARTEMIS_DATA_ROOT/user-files/Imports"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "LAUNCHPAD_BROWSER_DOWNLOAD_ROOT=$ARTEMIS_DATA_ROOT/user-files"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "HOUSTON_RECORDINGS_DIR=$ARTEMIS_DATA_ROOT/user-files/Recordings"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "printf 'installed=1"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "printf 'host_connected=%s"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "Unsafe dual ownership detected"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "Incomplete USB gadget state detected"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "RAUC progress monitoring is unavailable"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "rauc-slot-status"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "flash-firmware-bin)"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "rauc status --detailed --output-format=json"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "storage-status"
    check_file_contains "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" "exec systemctl reboot"
    check bash -n "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer"
  else
    image_user_owner="$(stat -c '%u:%g' "$ROOT_DIR$IMAGE_HOME" 2>/dev/null || true)"
    check_file_contains "$ROOT_DIR/etc/artemis/kiosk.env" "ARTEMIS_USB_TRANSFER_ENABLED=0"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files/Downloads"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files/Recordings"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files/Imports/NAM"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files/Imports/IR"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files/Imports/Samples"
    check test -d "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files/Updates"
    check_file_mode "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files" 755
    check_owner_group "$ROOT_DIR$ARTEMIS_DATA_ROOT/user-files" "$image_user_owner"
    check test ! -e "$ROOT_DIR/etc/artemis/usb-transfer.conf"
    check test ! -e "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer"
  fi
elif [ "${ARTEMIS_REQUIRE_DATA_PARTITION:-0}" = "1" ]; then
  printf '[artemis-build] validation failed: data partition is required but %s/data is not mounted\n' "$ROOT_DIR" >&2
  failures=$((failures + 1))
else
  warn "no mounted /data partition found; persistent data checks were skipped"
fi

# Artemis uses NetworkManager. Waiting for unmanaged networkd links can add a
# two-minute failed boot job; retain NetworkManager's own online semantics.
check_symlink_target "$ROOT_DIR/etc/systemd/system/systemd-networkd-wait-online.service" "/dev/null"
for audio_unit in artemis-jack.service artemis-guitarix@.service; do
  if grep -Eq '^Before=.*artemis-kiosk[.]service' "$ROOT_DIR/etc/systemd/system/$audio_unit"; then
    printf '[artemis-build] validation failed: %s delays the recovery UI\n' "$audio_unit" >&2
    failures=$((failures + 1))
  fi
  check_file_contains "$ROOT_DIR/etc/systemd/system/$audio_unit" "TimeoutStartSec=15"
done

if grep -qF "network-online.target" "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service"; then
  printf '[artemis-build] validation failed: artemis-kiosk.service waits for network-online.target\n' >&2
  failures=$((failures + 1))
fi

if [ "$ENABLE_KIOSK" = "1" ]; then
  check test -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-kiosk.service"
  check_symlink_target \
    "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-splash-handoff.service" \
    "../artemis-splash-handoff.service"
  check_symlink_target "$ROOT_DIR/etc/systemd/system/getty@tty1.service" "/dev/null"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service" "OnFailure=artemis-kiosk-recovery.service"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-kiosk-recovery.service" "TTYPath=/dev/tty1"
  check_file_contains "$ROOT_DIR/etc/systemd/system/plymouth-quit.service.d/artemis-handoff.conf" "ExecStart=-/usr/bin/true"
  check_file_contains "$ROOT_DIR/etc/systemd/system/plymouth-quit-wait.service.d/artemis-handoff.conf" "ExecStart=-/usr/bin/true"
  check_file_contains "$ROOT_DIR/etc/systemd/system/artemis-splash-handoff.service" \
    "ExecStart=/usr/local/sbin/artemis_splash_handoff"
  check_file_contains "$ROOT_DIR$IMAGE_HOME/.config/labwc/autostart" \
    "/usr/local/bin/artemis_wayland_splash &"
  check_file_contains "$ROOT_DIR$IMAGE_HOME/.config/labwc/autostart" \
    "/usr/local/bin/artemis_rotate_wayland || true"
  rotation_line="$(grep -nF '/usr/local/bin/artemis_rotate_wayland || true' \
    "$ROOT_DIR$IMAGE_HOME/.config/labwc/autostart" | cut -d: -f1 | head -n 1)"
  splash_line="$(grep -nF '/usr/local/bin/artemis_wayland_splash &' \
    "$ROOT_DIR$IMAGE_HOME/.config/labwc/autostart" | cut -d: -f1 | head -n 1)"
  if [ -z "$rotation_line" ] || [ -z "$splash_line" ] || [ "$rotation_line" -ge "$splash_line" ]; then
    printf '[artemis-build] validation failed: Wayland rotation does not precede splash painting\n' >&2
    failures=$((failures + 1))
  fi
fi

if [ -f "$ROOT_DIR/usr/lib/systemd/system/userconfig.service" ] ||
   [ -f "$ROOT_DIR/lib/systemd/system/userconfig.service" ]; then
  if [ -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/userconfig.service" ]; then
    printf '[artemis-build] validation failed: userconfig.service first-boot prompt is still enabled\n' >&2
    failures=$((failures + 1))
  fi
  if [ "$(readlink "$ROOT_DIR/etc/systemd/system/userconfig.service" 2>/dev/null || true)" != "/dev/null" ]; then
    printf '[artemis-build] validation failed: userconfig.service is not masked\n' >&2
    failures=$((failures + 1))
  fi
fi

if [ -f "$ROOT_DIR/var/lib/dpkg/status" ]; then
  check grep -q '^Package: alsa-utils$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: dmsetup$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: apulse$' "$ROOT_DIR/var/lib/dpkg/status"
  if [ "$AUDIO_CODEC" = "pcm3060" ] || [ "$AUDIO_CODEC" = "cs4282p" ]; then
    check grep -q '^Package: build-essential$' "$ROOT_DIR/var/lib/dpkg/status"
  fi
  check grep -q '^Package: device-tree-compiler$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: dosfstools$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: exfatprogs$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: i2c-tools$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: kmod$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: labwc$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: libasound2-plugins$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: plymouth$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: artemis-guitarix$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: rauc$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: rauc-service$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: raspi-utils$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: squashfs-tools$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: swaybg$' "$ROOT_DIR/var/lib/dpkg/status"
  check grep -q '^Package: wlr-randr$' "$ROOT_DIR/var/lib/dpkg/status"
  if ! grep -q '^Package: chromium$' "$ROOT_DIR/var/lib/dpkg/status" &&
     ! grep -q '^Package: chromium-browser$' "$ROOT_DIR/var/lib/dpkg/status"; then
    printf '[artemis-build] validation failed: no Chromium package recorded in dpkg status\n' >&2
    failures=$((failures + 1))
  fi
fi

check test -x "$ROOT_DIR/usr/bin/amixer"
check test -x "$ROOT_DIR/usr/bin/aplay"
check test -x "$ROOT_DIR/usr/bin/arecord"

if [ "$ENABLE_KIOSK" = "1" ] && [ "$SKIP_APP_INIT" = "1" ]; then
  printf '[artemis-build] validation failed: kiosk images require application initialization\n' >&2
  failures=$((failures + 1))
fi

if [ "$SKIP_APP_INIT" = "1" ]; then
  warn "application init was skipped; UI dist and firmware venv checks were not required"
else
  check test -s "$ROOT_DIR/usr/share/artemis/launchpad.tar.gz"
  check test -s "$ROOT_DIR/usr/share/fonts/opentype/artemis/CreatoDisplay-Black.otf"
  check test -f "$ROOT_DIR$APP_ROOT/src/launchpad/recovery/panel.py"
  check test -f "$ROOT_DIR$APP_ROOT/src/launchpad/ui/dist/index.html"
  check python3 "$ROOT_DIR$APP_ROOT/src/launchpad/bin/validate_assets.py" \
    "$ROOT_DIR$APP_ROOT/src/launchpad/ui/dist" \
    "$ROOT_DIR$APP_ROOT/src/launchpad/webkiosk/dismiss_extension"
  check test -x "$ROOT_DIR/usr/local/libexec/houston-capture"
  check test -f "$ROOT_DIR$APP_ROOT/src/houston/ui/dist/index.html"
  check test -f "$ROOT_DIR$APP_ROOT/src/groovebox/ui/dist/index.html"
  check test -x "$ROOT_DIR$APP_ROOT/src/artemis-fw/venv/bin/python"
  if [ -n "${ARTEMIS_APP_ASSETS_DIR:-}" ] ||
     [ -d "$ROOT_DIR/etc/artemis/app-assets" ]; then
    validate_app_asset_manifest houston
    validate_app_asset_manifest launchpad
    validate_app_asset_manifest groovebox
  fi
fi

if [ "$failures" -ne 0 ]; then
  die "$failures validation checks failed"
fi

log "validation passed"
