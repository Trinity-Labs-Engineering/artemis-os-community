#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_rauc.sh ROOT_DIR

Installs Artemis RAUC configuration into a mounted image rootfs.

Optional:
  ARTEMIS_RAUC_KEYRING=PATH             Public keyring certificate to install
  ARTEMIS_RAUC_COMPATIBLE=NAME          RAUC compatible, default: artemis-cm5
  ARTEMIS_RAUC_BOOTLOADER=NAME          RAUC bootloader, default: noop
  ARTEMIS_RAUC_ACTIVATE_INSTALLED=true|false
  ARTEMIS_RAUC_ROOTFS_0_DEVICE=PATH     Slot 0 device path
  ARTEMIS_RAUC_ROOTFS_1_DEVICE=PATH     Slot 1 device path
  ARTEMIS_AB_BOOT_LAYOUT=1              Install full boot A/B integration
  ARTEMIS_BOOTSEL_DEVICE=PATH           Selector partition device path
  ARTEMIS_RAUC_BOOTFS_0_DEVICE=PATH     Boot slot 0 device path
  ARTEMIS_RAUC_BOOTFS_1_DEVICE=PATH     Boot slot 1 device path
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
RAUC_KEYRING="${ARTEMIS_RAUC_KEYRING:-$(repo_root_from_script)/build/keyring/rauc-dev.cert.pem}"
RAUC_COMPATIBLE="${ARTEMIS_RAUC_COMPATIBLE:-artemis-cm5}"
RAUC_BOOTLOADER="${ARTEMIS_RAUC_BOOTLOADER:-noop}"
RAUC_ROOTFS_0_DEVICE="${ARTEMIS_RAUC_ROOTFS_0_DEVICE:-/dev/disk/by-partlabel/rootfs-a}"
RAUC_ROOTFS_1_DEVICE="${ARTEMIS_RAUC_ROOTFS_1_DEVICE:-/dev/disk/by-partlabel/rootfs-b}"
RAUC_BOOT_LABEL="${ARTEMIS_RAUC_BOOT_LABEL:-bootfs}"
AB_BOOT_LAYOUT="${ARTEMIS_AB_BOOT_LAYOUT:-0}"
BOOTSEL_DEVICE="${ARTEMIS_BOOTSEL_DEVICE:-}"
RAUC_BOOTFS_0_DEVICE="${ARTEMIS_RAUC_BOOTFS_0_DEVICE:-}"
RAUC_BOOTFS_1_DEVICE="${ARTEMIS_RAUC_BOOTFS_1_DEVICE:-}"
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  RAUC_ACTIVATE_INSTALLED="${ARTEMIS_RAUC_ACTIVATE_INSTALLED:-true}"
else
  RAUC_ACTIVATE_INSTALLED="${ARTEMIS_RAUC_ACTIVATE_INSTALLED:-false}"
fi

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
validate_abs_path "$RAUC_ROOTFS_0_DEVICE"
validate_abs_path "$RAUC_ROOTFS_1_DEVICE"
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  validate_abs_path "$BOOTSEL_DEVICE"
  validate_abs_path "$RAUC_BOOTFS_0_DEVICE"
  validate_abs_path "$RAUC_BOOTFS_1_DEVICE"
fi

case "$RAUC_COMPATIBLE" in
  ''|*[$'\n\r']*) die "invalid ARTEMIS_RAUC_COMPATIBLE value" ;;
esac
case "$RAUC_BOOTLOADER" in
  ''|*[$'\n\r']*) die "invalid ARTEMIS_RAUC_BOOTLOADER value" ;;
esac
case "$RAUC_ACTIVATE_INSTALLED" in
  true|false) ;;
  *) die "ARTEMIS_RAUC_ACTIVATE_INSTALLED must be true or false" ;;
esac
case "$AB_BOOT_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_BOOT_LAYOUT must be 0 or 1" ;;
esac
if [ "$AB_BOOT_LAYOUT" = "1" ] && [ "$RAUC_BOOTLOADER" != "custom" ]; then
  die "ARTEMIS_AB_BOOT_LAYOUT=1 requires ARTEMIS_RAUC_BOOTLOADER=custom"
fi

validate_public_keyring() {
  [ -f "$RAUC_KEYRING" ] || die "RAUC public keyring not found: $RAUC_KEYRING"
  if grep -q "PRIVATE KEY" "$RAUC_KEYRING"; then
    die "RAUC keyring must be a public certificate, not a private key: $RAUC_KEYRING"
  fi
  grep -q "BEGIN CERTIFICATE" "$RAUC_KEYRING" ||
    die "RAUC keyring does not look like a PEM certificate: $RAUC_KEYRING"
}

write_system_conf() {
  mkdir -p "$ROOT_DIR/etc/rauc"
  cat > "$ROOT_DIR/etc/rauc/system.conf" <<EOF
[system]
compatible=$RAUC_COMPATIBLE
bootloader=$RAUC_BOOTLOADER
activate-installed=$RAUC_ACTIVATE_INSTALLED
data-directory=/data/rauc
bundle-formats=verity

[keyring]
path=/etc/rauc/keyring.pem

[slot.rootfs.0]
device=$RAUC_ROOTFS_0_DEVICE
type=ext4
bootname=rootfs.0

[slot.rootfs.1]
device=$RAUC_ROOTFS_1_DEVICE
type=ext4
bootname=rootfs.1
EOF
  if [ "$AB_BOOT_LAYOUT" = "1" ]; then
    cat >> "$ROOT_DIR/etc/rauc/system.conf" <<EOF

[handlers]
pre-install=/usr/lib/rauc/artemis-profile-check
bootloader-custom-backend=/usr/lib/rauc/artemis-rpi-firmware-boot

[slot.bootfs.0]
device=$RAUC_BOOTFS_0_DEVICE
type=vfat
parent=rootfs.0

[slot.bootfs.1]
device=$RAUC_BOOTFS_1_DEVICE
type=vfat
parent=rootfs.1
EOF
  fi
  chown root:root "$ROOT_DIR/etc/rauc/system.conf"
  chmod 0644 "$ROOT_DIR/etc/rauc/system.conf"
}

install_keyring() {
  mkdir -p "$ROOT_DIR/etc/rauc"
  install -m 0644 -o root -g root "$RAUC_KEYRING" "$ROOT_DIR/etc/rauc/keyring.pem"
}

write_modules_load() {
  mkdir -p "$ROOT_DIR/etc/modules-load.d"
  cat > "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf" <<'EOF'
dm_mod
dm_verity
nbd
loop
squashfs
EOF
  chown root:root "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf"
  chmod 0644 "$ROOT_DIR/etc/modules-load.d/artemis-rauc.conf"
}

make_fstab_slot_neutral() {
  local fstab="$ROOT_DIR/etc/fstab"
  local tmp status

  [ -f "$fstab" ] || die "fstab not found: $fstab"

  tmp="$(mktemp "$fstab.XXXXXX")"
  set +e
  awk -v boot_label="$RAUC_BOOT_LABEL" -v ab_boot_layout="$AB_BOOT_LAYOUT" '
    /^[[:space:]]*#/ || NF < 4 {
      print
      next
    }

    $2 == "/" {
      printf "/dev/root\t%s\t%s\t%s\t%s\t%s\n", $2, $3, $4, ($5 == "" ? "0" : $5), ($6 == "" ? "1" : $6)
      saw_root = 1
      next
    }

    $2 == "/boot/firmware" {
      if (ab_boot_layout == "1") {
        saw_boot = 1
        next
      }
      printf "LABEL=%s\t%s\t%s\t%s\t%s\t%s\n", boot_label, $2, $3, $4, ($5 == "" ? "0" : $5), ($6 == "" ? "2" : $6)
      saw_boot = 1
      next
    }

    { print }

    END {
      if (!saw_root || (ab_boot_layout != "1" && !saw_boot)) {
        exit 42
      }
    }
  ' "$fstab" > "$tmp"
  status="$?"
  set -e
  if [ "$status" -ne 0 ]; then
    rm -f "$tmp"
    if [ "$status" -eq 42 ]; then
      if [ "$AB_BOOT_LAYOUT" = "1" ]; then
        die "could not find root entry in $fstab"
      fi
      die "could not find root and boot entries in $fstab"
    fi
    return "$status"
  fi
  mv "$tmp" "$fstab"
  chown root:root "$fstab"
  chmod 0644 "$fstab"
}

install_ab_boot_config() {
  [ "$AB_BOOT_LAYOUT" = "1" ] || return 0

  mkdir -p "$ROOT_DIR/etc/artemis"
  cat > "$ROOT_DIR/etc/artemis/boot-ab.conf" <<EOF
BOOTSEL_DEVICE=$BOOTSEL_DEVICE
BOOTFS_0_DEVICE=$RAUC_BOOTFS_0_DEVICE
BOOTFS_1_DEVICE=$RAUC_BOOTFS_1_DEVICE
BOOTFS_0_PARTITION=2
BOOTFS_1_PARTITION=3
ROOTFS_0_DEVICE=$RAUC_ROOTFS_0_DEVICE
ROOTFS_1_DEVICE=$RAUC_ROOTFS_1_DEVICE
BOOTFS_MOUNT_OPTIONS=$([ "${ARTEMIS_BUILD_PROFILE:-default}" = sd-production ] && printf ro,noatime || printf defaults)
EOF
  chown root:root "$ROOT_DIR/etc/artemis/boot-ab.conf"
  chmod 0644 "$ROOT_DIR/etc/artemis/boot-ab.conf"
}

install_active_boot_mount() {
  [ "$AB_BOOT_LAYOUT" = "1" ] || return 0

  mkdir -p "$ROOT_DIR/usr/local/bin" "$ROOT_DIR/etc/systemd/system/multi-user.target.wants"
  cat > "$ROOT_DIR/usr/local/bin/artemis_mount_active_bootfs" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

CONF=/etc/artemis/boot-ab.conf
[ -f "$CONF" ] || exit 0
# shellcheck disable=SC1090
. "$CONF"

slot="$(tr ' ' '\n' < /proc/cmdline | awk -F= '$1 == "rauc.slot" { print $2; exit }')"
case "$slot" in
  rootfs.0) device="$BOOTFS_0_DEVICE" ;;
  rootfs.1) device="$BOOTFS_1_DEVICE" ;;
  *) exit 0 ;;
esac

mkdir -p /boot/firmware
if mountpoint -q /boot/firmware; then
  current="$(findmnt -n -o SOURCE --target /boot/firmware || true)"
  [ "$current" = "$device" ] && exit 0
  umount /boot/firmware
fi
mount -o "${BOOTFS_MOUNT_OPTIONS:-defaults}" "$device" /boot/firmware
EOF
  chmod 0755 "$ROOT_DIR/usr/local/bin/artemis_mount_active_bootfs"
  chown root:root "$ROOT_DIR/usr/local/bin/artemis_mount_active_bootfs"

  cat > "$ROOT_DIR/etc/systemd/system/artemis-bootfs.mount-active.service" <<'EOF'
[Unit]
Description=Mount active Artemis bootfs
After=local-fs.target
Before=rauc.service multi-user.target
ConditionPathExists=/etc/artemis/boot-ab.conf

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/bin/artemis_mount_active_bootfs
ExecStop=/bin/sh -c 'mountpoint -q /boot/firmware && umount /boot/firmware || true'

[Install]
WantedBy=multi-user.target
EOF
  ln -sfn ../artemis-bootfs.mount-active.service \
    "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-bootfs.mount-active.service"
}

install_rauc_backend() {
  [ "$AB_BOOT_LAYOUT" = "1" ] || return 0

  mkdir -p "$ROOT_DIR/usr/lib/rauc" "$ROOT_DIR/etc/systemd/system/multi-user.target.wants" "$ROOT_DIR/etc/systemd/system.conf.d"
  install -m755 "$SCRIPT_DIR/../rootfs/usr/lib/rauc/artemis-profile-check" "$ROOT_DIR/usr/lib/rauc/"
  cat > "$ROOT_DIR/usr/lib/rauc/artemis-rpi-firmware-boot" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

CONF=/etc/artemis/boot-ab.conf
STATE_DIR=/data/rauc
STATE_FILE="$STATE_DIR/artemis-boot-state"

[ -f "$CONF" ] || { echo "missing $CONF" >&2; exit 1; }
# shellcheck disable=SC1090
. "$CONF"

slot_to_partition() {
  case "$1" in
    rootfs.0) printf '%s\n' "$BOOTFS_0_PARTITION" ;;
    rootfs.1) printf '%s\n' "$BOOTFS_1_PARTITION" ;;
    *) return 1 ;;
  esac
}

partition_to_slot() {
  case "$1" in
    "$BOOTFS_0_PARTITION") printf 'rootfs.0\n' ;;
    "$BOOTFS_1_PARTITION") printf 'rootfs.1\n' ;;
    *) return 1 ;;
  esac
}

other_slot() {
  case "$1" in
    rootfs.0) printf 'rootfs.1\n' ;;
    rootfs.1) printf 'rootfs.0\n' ;;
    *) return 1 ;;
  esac
}

with_selector_mount() {
  local callback mount_dir status cleanup_status
  callback="$1"
  shift
  mount_dir="$(mktemp -d /run/artemis-bootsel.XXXXXX)"
  local mount_options=rw
  [ "$callback" != get_primary_from_mount ] || mount_options=ro
  if ! mount -o "$mount_options" "$BOOTSEL_DEVICE" "$mount_dir"; then
    rmdir "$mount_dir"
    return 1
  fi
  set +e
  "$callback" "$mount_dir" "$@"
  status="$?"
  sync "$mount_dir" || true
  umount "$mount_dir"
  cleanup_status="$?"
  rmdir "$mount_dir"
  set -e
  [ "$status" -eq 0 ] || return "$status"
  [ "$cleanup_status" -eq 0 ] || return "$cleanup_status"
  return "$status"
}

read_boot_partition_from_file() {
  local file="$1"
  local section="$2"
  awk -v section="$section" '
    /^\[/ {
      active = ($0 == "[" section "]")
      next
    }
    active && $1 ~ /^boot_partition=/ {
      split($1, parts, "=")
      print parts[2]
      exit
    }
  ' "$file"
}

get_primary_from_mount() {
  local mount_dir="$1"
  local partition
  partition="$(read_boot_partition_from_file "$mount_dir/autoboot.txt" all)"
  partition_to_slot "$partition"
}

write_autoboot_for_primary() {
  local mount_dir="$1"
  local primary_slot="$2"
  local primary_partition try_partition try_slot
  [ "$(get_primary_from_mount "$mount_dir")" != "$primary_slot" ] || return 0
  primary_partition="$(slot_to_partition "$primary_slot")"
  try_slot="$(other_slot "$primary_slot")"
  try_partition="$(slot_to_partition "$try_slot")"
  cat > "$mount_dir/autoboot.txt.tmp" <<EOF_AUTOSLOT
[all]
tryboot_a_b=1
boot_partition=$primary_partition
[tryboot]
boot_partition=$try_partition
EOF_AUTOSLOT
  mv "$mount_dir/autoboot.txt.tmp" "$mount_dir/autoboot.txt"
}

set_tryboot_target_on_mount() {
  local mount_dir="$1"
  local target_slot="$2"
  local primary_slot primary_partition target_partition
  primary_slot="$(get_primary_from_mount "$mount_dir")"
  primary_partition="$(slot_to_partition "$primary_slot")"
  target_partition="$(slot_to_partition "$target_slot")"
  cat > "$mount_dir/autoboot.txt.tmp" <<EOF_AUTOSLOT
[all]
tryboot_a_b=1
boot_partition=$primary_partition
[tryboot]
boot_partition=$target_partition
EOF_AUTOSLOT
  mv "$mount_dir/autoboot.txt.tmp" "$mount_dir/autoboot.txt"
}

ensure_state_file() {
  mkdir -p "$STATE_DIR"
  [ -f "$STATE_FILE" ] || {
    printf 'rootfs.0=good\nrootfs.1=bad\n' > "$STATE_FILE"
    chmod 0644 "$STATE_FILE"
  }
}

set_slot_state() {
  local slot="$1"
  local state="$2"
  local tmp
  ensure_state_file
  tmp="$(mktemp "$STATE_FILE.XXXXXX")"
  awk -F= -v slot="$slot" -v state="$state" '
    $1 == slot {
      print slot "=" state
      wrote = 1
      next
    }
    { print }
    END {
      if (!wrote) {
        print slot "=" state
      }
    }
  ' "$STATE_FILE" > "$tmp"
  mv "$tmp" "$STATE_FILE"
}

get_slot_state() {
  local slot="$1"
  ensure_state_file
  awk -F= -v slot="$slot" '$1 == slot { print $2; found = 1; exit } END { exit !found }' "$STATE_FILE" ||
    printf 'bad\n'
}

current_slot() {
  local cmdline_slot partition
  cmdline_slot="$(tr ' ' '\n' < /proc/cmdline | awk -F= '$1 == "rauc.slot" { print $2; exit }')"
  if [ -n "$cmdline_slot" ]; then
    printf '%s\n' "$cmdline_slot"
    return 0
  fi
  if [ -r /proc/device-tree/chosen/bootloader/partition ]; then
    partition="$(od -An -tu4 -N4 /proc/device-tree/chosen/bootloader/partition | xargs)"
    partition_to_slot "$partition"
    return 0
  fi
  return 1
}

set_tryboot_flag() {
  command -v vcmailbox >/dev/null 2>&1 || {
    echo "vcmailbox is required to set Raspberry Pi tryboot" >&2
    return 1
  }
  vcmailbox 0x00038064 4 0 1 >/dev/null
}

case "${1:-}" in
  get-primary)
    with_selector_mount get_primary_from_mount
    ;;
  set-primary)
    slot="${2:-}"
    slot_to_partition "$slot" >/dev/null
    with_selector_mount set_tryboot_target_on_mount "$slot"
    set_tryboot_flag
    set_slot_state "$slot" bad
    ;;
  get-state)
    slot="${2:-}"
    slot_to_partition "$slot" >/dev/null
    get_slot_state "$slot"
    ;;
  set-state)
    slot="${2:-}"
    state="${3:-}"
    slot_to_partition "$slot" >/dev/null
    case "$state" in good|bad) ;; *) exit 1 ;; esac
    set_slot_state "$slot" "$state"
    if [ "$state" = "good" ]; then
      if [ "$(current_slot || true)" = "$slot" ]; then
        with_selector_mount write_autoboot_for_primary "$slot"
      fi
    fi
    ;;
  get-current)
    current_slot
    ;;
  *)
    echo "usage: $0 get-primary|set-primary SLOT|get-state SLOT|set-state SLOT STATE|get-current" >&2
    exit 2
    ;;
esac
EOF
  chmod 0755 "$ROOT_DIR/usr/lib/rauc/artemis-rpi-firmware-boot"
  chown root:root "$ROOT_DIR/usr/lib/rauc/artemis-rpi-firmware-boot"

  local payload_root
  payload_root="$(repo_root_from_script)/build/rootfs"
  mkdir -p "$ROOT_DIR/usr/local/sbin"
  install -m 0755 -o root -g root \
    "$payload_root/usr/local/sbin/artemis_rauc_boot_health" \
    "$ROOT_DIR/usr/local/sbin/artemis_rauc_boot_health"
  install -m 0644 -o root -g root \
    "$payload_root/etc/systemd/system/artemis-rauc-mark-good.service" \
    "$ROOT_DIR/etc/systemd/system/artemis-rauc-mark-good.service"
  ln -sfn ../artemis-rauc-mark-good.service \
    "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-rauc-mark-good.service"

  cat > "$ROOT_DIR/etc/systemd/system.conf.d/90-artemis-watchdog.conf" <<'EOF'
[Manager]
RuntimeWatchdogSec=30
ShutdownWatchdogSec=10min
EOF
}

log "configuring RAUC update support"
validate_public_keyring
install_keyring
write_system_conf
write_modules_load
make_fstab_slot_neutral
install_ab_boot_config
install_active_boot_mount
install_rauc_backend
log "configured RAUC support with keyring $RAUC_KEYRING"
