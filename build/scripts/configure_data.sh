#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_data.sh ROOT_DIR

Creates the Artemis /data layout, fstab entries, persistent system-state bind
mounts, and the optional exFAT USB transfer image in a mounted image.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root
require_cmd mountpoint
require_cmd rsync
require_cmd fallocate
require_cmd numfmt
require_cmd blkid

ROOT_DIR="$1"
CHROOT="$SCRIPT_DIR/chroot_exec.sh"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_HOME="/home/$IMAGE_USER"
ARTEMIS_DATA_ROOT="${ARTEMIS_DATA_ROOT:-/data/artemis}"
USB_TRANSFER_SIZE="${ARTEMIS_USB_TRANSFER_SIZE-2G}"
USB_TRANSFER_RESERVE_BYTES="${ARTEMIS_USB_TRANSFER_RESERVE_BYTES:-536870912}"

validate_user_name "$IMAGE_USER"
validate_abs_path "$ARTEMIS_DATA_ROOT"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

if ! mountpoint -q "$ROOT_DIR/data"; then
  if [ "${ARTEMIS_REQUIRE_DATA_PARTITION:-0}" = "1" ]; then
    die "data partition is required, but $ROOT_DIR/data is not mounted"
  fi
  warn "no mounted /data partition found; skipping persistent data setup"
  exit 0
fi

HOST_ARTEMIS_DATA_ROOT="$ROOT_DIR$ARTEMIS_DATA_ROOT"

size_to_bytes() {
  local size="$1"

  numfmt --from=iec "$size" 2>/dev/null ||
    numfmt --from=si "$size" 2>/dev/null
}

prepare_usb_transfer() {
  local usb_dir="$HOST_ARTEMIS_DATA_ROOT/usb"
  local backing_file="$usb_dir/transfer.img"
  local mount_dir="$HOST_ARTEMIS_DATA_ROOT/user-files"
  local target_backing_file="$ARTEMIS_DATA_ROOT/usb/transfer.img"
  local target_mount_dir="$ARTEMIS_DATA_ROOT/user-files"
  local config_file="$ROOT_DIR/etc/artemis/usb-transfer.conf"
  local size_bytes available_bytes required_bytes existing_type image_uid image_gid
  local usb_vendor_id usb_product_id usb_manufacturer usb_product
  local mounted=0

  if [ -z "$USB_TRANSFER_SIZE" ] || [ "$USB_TRANSFER_SIZE" = "0" ]; then
    rm -f "$config_file"
    mkdir -p \
      "$mount_dir/Downloads" \
      "$mount_dir/Recordings" \
      "$mount_dir/Imports/NAM" \
      "$mount_dir/Imports/IR" \
      "$mount_dir/Imports/Samples" \
      "$mount_dir/Updates"
    "$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "$target_mount_dir"
    log "USB gadget disabled; created local user-files directories"
    return 0
  fi

  size_bytes="$(size_to_bytes "$USB_TRANSFER_SIZE")" ||
    die "invalid ARTEMIS_USB_TRANSFER_SIZE value: $USB_TRANSFER_SIZE"
  [ "$size_bytes" -gt 0 ] || die "ARTEMIS_USB_TRANSFER_SIZE must be greater than zero"
  case "$USB_TRANSFER_RESERVE_BYTES" in
    ''|*[!0-9]*) die "ARTEMIS_USB_TRANSFER_RESERVE_BYTES must be a byte count" ;;
  esac

  mkdir -p "$usb_dir" "$mount_dir" "$ROOT_DIR/etc/artemis"
  if [ "${ARTEMIS_AUTO_STORAGE:-0}" = 1 ]; then
    [ ! -e "$backing_file" ] || die "unexpected factory USB backing file"
    # Keep the application group writable for e.g. Factory Reset markers.
    # Sticky + root ownership protects the two root-owned child directories.
    chown root "$HOST_ARTEMIS_DATA_ROOT"
    chmod 1775 "$HOST_ARTEMIS_DATA_ROOT"
  elif [ ! -f "$backing_file" ]; then
    available_bytes="$(df -B1 --output=avail "$ROOT_DIR/data" | tail -n 1 | tr -d '[:space:]')"
    required_bytes=$((size_bytes + USB_TRANSFER_RESERVE_BYTES))
    [ "$available_bytes" -ge "$required_bytes" ] ||
      die "/data has $available_bytes bytes free; USB transfer needs $size_bytes bytes plus a $USB_TRANSFER_RESERVE_BYTES byte internal-state reserve"
    log "allocating $USB_TRANSFER_SIZE USB transfer filesystem"
    fallocate -l "$size_bytes" "$backing_file"
    chmod 0600 "$backing_file"
    chown root:root "$backing_file"
    "$CHROOT" "$ROOT_DIR" /usr/sbin/mkfs.exfat -L ARTEMIS "$target_backing_file"
  else
    [ "$(stat -c '%s' "$backing_file")" -eq "$size_bytes" ] ||
      die "existing USB transfer image size does not match ARTEMIS_USB_TRANSFER_SIZE=$USB_TRANSFER_SIZE"
    existing_type="$(blkid -p -s TYPE -o value "$backing_file" 2>/dev/null || true)"
    [ "$existing_type" = "exfat" ] || die "existing USB transfer image is not exFAT: $backing_file"
  fi

  image_uid="$("$CHROOT" "$ROOT_DIR" id -u "$IMAGE_USER")"
  image_gid="$("$CHROOT" "$ROOT_DIR" id -g "$IMAGE_USER")"
  usb_vendor_id="${ARTEMIS_USB_VENDOR_ID:-0x1d6b}"
  usb_product_id="${ARTEMIS_USB_PRODUCT_ID:-0x0104}"
  usb_manufacturer="${ARTEMIS_USB_MANUFACTURER:-Trinity Labs}"
  usb_product="${ARTEMIS_USB_PRODUCT:-Artemis Data Transfer}"
  case "$usb_vendor_id:$usb_product_id" in
    0x[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]:0x[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]) ;;
    *) die "ARTEMIS_USB_VENDOR_ID and ARTEMIS_USB_PRODUCT_ID must use 0x0000 form" ;;
  esac
  case "$usb_manufacturer:$usb_product" in
    *$'\n'*|*$'\r'*|:|*:|:*) die "invalid USB manufacturer or product string" ;;
  esac
  if [ "${ARTEMIS_AUTO_STORAGE:-0}" != 1 ]; then
    mount -t exfat \
      -o "loop,rw,uid=$image_uid,gid=$image_gid,fmask=0022,dmask=0022" \
      "$backing_file" "$mount_dir"
    mounted=1
    cleanup_usb_transfer_mount() {
      if [ "$mounted" = "1" ] && mountpoint -q "$mount_dir"; then
        sync -f "$mount_dir" 2>/dev/null || sync
        umount "$mount_dir"
      fi
    }
    trap cleanup_usb_transfer_mount RETURN ERR

    mkdir -p \
      "$mount_dir/Downloads" \
      "$mount_dir/Recordings" \
      "$mount_dir/Imports/NAM" \
      "$mount_dir/Imports/IR" \
      "$mount_dir/Imports/Samples" \
      "$mount_dir/Updates"
    sync -f "$mount_dir" 2>/dev/null || sync
    umount "$mount_dir"
    mounted=0
    trap - RETURN ERR
    chown root:root "$backing_file"
    chmod 0600 "$backing_file"
  fi

  {
    printf 'BACKING_FILE=%q\n' "$target_backing_file"
    printf 'MOUNT_POINT=%q\n' "$target_mount_dir"
    printf 'MOUNT_UID=%q\n' "$image_uid"
    printf 'MOUNT_GID=%q\n' "$image_gid"
    printf 'USB_VENDOR_ID=%q\n' "$usb_vendor_id"
    printf 'USB_PRODUCT_ID=%q\n' "$usb_product_id"
    printf 'USB_MANUFACTURER=%q\n' "$usb_manufacturer"
    printf 'USB_PRODUCT=%q\n' "$usb_product"
  } > "$config_file"
  chown root:root "$usb_dir" "$mount_dir" "$config_file"
  chmod 0700 "$usb_dir"
  chmod 0755 "$mount_dir"
  chmod 0644 "$config_file"
  log "configured USB transfer at $target_backing_file"
}

copy_seed_dir() {
  local source="$1"
  local dest="$2"

  mkdir -p "$dest"
  if [ -d "$source" ]; then
    rsync -a "$source"/ "$dest"/
  fi
}

prepare_root_bind_dir() {
  local source_rel="$1"
  local data_rel="$2"
  local mode="$3"
  local source="$ROOT_DIR$source_rel"
  local dest="$ROOT_DIR$data_rel"

  mkdir -p "$source" "$dest"
  if [ -d "$source" ]; then
    rsync -a "$source"/ "$dest"/
  fi
  chown -R root:root "$dest"
  chmod "$mode" "$dest"
}

prepare_root_bind_dir_preserve() {
  local source_rel="$1"
  local data_rel="$2"
  local mode="$3"
  local source="$ROOT_DIR$source_rel"
  local dest="$ROOT_DIR$data_rel"

  mkdir -p "$source" "$dest"
  if [ -d "$source" ]; then
    rsync -a "$source"/ "$dest"/
  fi
  chmod "$mode" "$dest"
}

prepare_root_bind_file() {
  local source_rel="$1"
  local data_rel="$2"
  local mode="$3"
  local source="$ROOT_DIR$source_rel"
  local dest="$ROOT_DIR$data_rel"

  mkdir -p "$(dirname "$source")" "$(dirname "$dest")"
  if [ -f "$source" ]; then
    cp -a "$source" "$dest"
  else
    touch "$source" "$dest"
  fi
  chown root:root "$dest"
  chmod "$mode" "$dest"
}

write_networkmanager_state() {
  local state_file="$1"

  mkdir -p "$(dirname "$state_file")"
  cat > "$state_file" <<'EOF'
[main]
NetworkingEnabled=true
WirelessEnabled=true
WWANEnabled=true
EOF
  chown root:root "$state_file"
  chmod 0644 "$state_file"
}

write_fstab_block() {
  local fstab="$ROOT_DIR/etc/fstab"
  local tmp

  mkdir -p "$ROOT_DIR/etc"
  touch "$fstab"
  tmp="$(mktemp "$fstab.XXXXXX")"
  awk '
    /^# BEGIN ARTEMIS DATA$/ { skip = 1; next }
    /^# END ARTEMIS DATA$/ { skip = 0; next }
    !skip { print }
  ' "$fstab" > "$tmp"
  mv "$tmp" "$fstab"

  cat >> "$fstab" <<'EOF'
# BEGIN ARTEMIS DATA
LABEL=ARTEMIS-DATA /data ext4 defaults,nofail 0 2
/data/system/NetworkManager/system-connections /etc/NetworkManager/system-connections none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/NetworkManager/lib /var/lib/NetworkManager none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/bluetooth /var/lib/bluetooth none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/systemd-rfkill /var/lib/systemd/rfkill none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/systemd-timesync /var/lib/systemd/timesync none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/alsa /var/lib/alsa none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/cloud /var/lib/cloud none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/log /var/log none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/systemd-backlight /var/lib/systemd/backlight none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/systemd-timers /var/lib/systemd/timers none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/systemd-random-seed /var/lib/systemd/random-seed none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
/data/system/backups /var/backups none bind,nofail,x-systemd.requires-mounts-for=/data 0 0
# END ARTEMIS DATA
EOF
  chown root:root "$fstab"
  chmod 0644 "$fstab"
}

log "configuring persistent /data layout"

mkdir -p \
  "$HOST_ARTEMIS_DATA_ROOT/applications" \
  "$HOST_ARTEMIS_DATA_ROOT/cache/npm" \
  "$HOST_ARTEMIS_DATA_ROOT/cache/pip" \
  "$HOST_ARTEMIS_DATA_ROOT/config/labwc" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/groovebox" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/Downloads" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/IR" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/NAM" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/houston-chromium-profile" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/launchpad/chromium-profile" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/logs/houston/audio" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/logs/houston/plugins" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/logs/launchpad" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/run/houston" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data/state/houston" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/recordings" \
  "$HOST_ARTEMIS_DATA_ROOT/share" \
  "$HOST_ARTEMIS_DATA_ROOT/state"

copy_seed_dir \
  "$ROOT_DIR$IMAGE_HOME/artemis-os/src/houston/data" \
  "$HOST_ARTEMIS_DATA_ROOT/houston/data"

prepare_root_bind_dir \
  /etc/NetworkManager/system-connections \
  /data/system/NetworkManager/system-connections \
  0700
prepare_root_bind_dir /var/lib/NetworkManager /data/system/NetworkManager/lib 0755
write_networkmanager_state "$ROOT_DIR/var/lib/NetworkManager/NetworkManager.state"
write_networkmanager_state "$ROOT_DIR/data/system/NetworkManager/lib/NetworkManager.state"
prepare_root_bind_dir /var/lib/bluetooth /data/system/bluetooth 0700
prepare_root_bind_dir /var/lib/systemd/rfkill /data/system/systemd-rfkill 0755
prepare_root_bind_dir /var/lib/systemd/timesync /data/system/systemd-timesync 0755
prepare_root_bind_dir /var/lib/alsa /data/system/alsa 0755
prepare_root_bind_dir /var/lib/cloud /data/system/cloud 0755
prepare_root_bind_dir_preserve /var/log /data/system/log 0755
prepare_root_bind_dir /var/lib/systemd/backlight /data/system/systemd-backlight 0755
prepare_root_bind_dir /var/lib/systemd/timers /data/system/systemd-timers 0755
prepare_root_bind_file /var/lib/systemd/random-seed /data/system/systemd-random-seed 0600
prepare_root_bind_dir /var/backups /data/system/backups 0755
write_fstab_block

"$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "$ARTEMIS_DATA_ROOT"

prepare_usb_transfer

log "configured /data persistence at $ARTEMIS_DATA_ROOT"
