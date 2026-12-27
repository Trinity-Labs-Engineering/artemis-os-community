#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_usb_transfer.sh ROOT_DIR

Installs the Artemis USB transfer helper, systemd service, kernel module list,
and narrow sudo policy. configure_data.sh creates the backing filesystem.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
TRANSFER_SIZE="${ARTEMIS_USB_TRANSFER_SIZE-2G}"
HELPER_SOURCE="$REPO_ROOT/build/rootfs/usr/local/sbin/artemis-usb-transfer"
UNIT_SOURCE="$REPO_ROOT/build/rootfs/etc/systemd/system/artemis-usb-transfer.service"

validate_user_name "$IMAGE_USER"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

if [ -z "$TRANSFER_SIZE" ] || [ "$TRANSFER_SIZE" = "0" ]; then
  log "USB data transfer is disabled for this image"
  rm -f \
    "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer" \
    "$ROOT_DIR/etc/systemd/system/artemis-usb-transfer.service" \
    "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-usb-transfer.service" \
    "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/usb-transfer.conf" \
    "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" \
    "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer"
  exit 0
fi

[ -f "$ROOT_DIR/etc/artemis/usb-transfer.conf" ] ||
  die "USB transfer configuration was not created by configure_data.sh"
if [ "${ARTEMIS_AUTO_STORAGE:-0}" = 1 ]; then
  python3 -B "$SCRIPT_DIR/../storage/factory.py" validate "$ROOT_DIR" "$ARTEMIS_FACTORY_DISK"
else
  [ -f "$ROOT_DIR/data/artemis/usb/transfer.img" ] ||
    die "USB transfer backing image was not created by configure_data.sh"
fi
[ -f "$HELPER_SOURCE" ] || die "USB transfer helper source not found: $HELPER_SOURCE"
[ -f "$UNIT_SOURCE" ] || die "USB transfer unit source not found: $UNIT_SOURCE"

install -D -m 0755 -o root -g root \
  "$HELPER_SOURCE" "$ROOT_DIR/usr/local/sbin/artemis-usb-transfer"
install -D -m 0644 -o root -g root \
  "$UNIT_SOURCE" "$ROOT_DIR/etc/systemd/system/artemis-usb-transfer.service"

mkdir -p \
  "$ROOT_DIR/etc/modules-load.d" \
  "$ROOT_DIR/etc/sudoers.d" \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants" \
  "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d"

cat > "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" <<'EOF'
dwc2
libcomposite
usb_f_mass_storage
EOF

cat > "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" <<EOF
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer status
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer enable
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer disable
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer install-update *.raucb
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer flash-firmware
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer flash-firmware-bin *
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer flash-firmware-elf *
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer update-status
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer rauc-slot-status
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer rollback rootfs.0, /usr/local/sbin/artemis-usb-transfer rollback rootfs.1
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer storage-status
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer reboot
EOF

cat > "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/usb-transfer.conf" <<'EOF'
[Unit]
Wants=artemis-usb-transfer.service
After=artemis-usb-transfer.service
EOF

chown root:root \
  "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" \
  "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer" \
  "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/usb-transfer.conf"
chmod 0644 \
  "$ROOT_DIR/etc/modules-load.d/artemis-usb-transfer.conf" \
  "$ROOT_DIR/etc/systemd/system/artemis-kiosk.service.d/usb-transfer.conf"
chmod 0440 "$ROOT_DIR/etc/sudoers.d/020-artemis-usb-transfer"

ln -sfn ../artemis-usb-transfer.service \
  "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-usb-transfer.service"

log "installed Artemis USB transfer service"
