#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
WORK_DIR="$(mktemp -d /tmp/artemis-configure-rauc-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT
ROOT_DIR="$WORK_DIR/root"
mkdir -p "$ROOT_DIR/etc" "$WORK_DIR/bin"
printf '/dev/root / ext4 defaults 0 1\nLABEL=bootfs /boot/firmware vfat defaults 0 2\n' > "$ROOT_DIR/etc/fstab"

cat > "$WORK_DIR/bin/id" <<'EOF'
#!/bin/sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
cat > "$WORK_DIR/bin/chown" <<'EOF'
#!/bin/sh
exit 0
EOF
# Permit an unprivileged fixture install without changing ownership.
cat > "$WORK_DIR/bin/install" <<'EOF'
#!/usr/bin/env python3
import os
import sys
args = []
values = iter(sys.argv[1:])
for value in values:
    if value in ('-o', '-g'):
        next(values)
    else:
        args.append(value)
os.execv('/usr/bin/install', ['install', *args])
EOF
chmod +x "$WORK_DIR/bin/"*

configure() {
  PATH="$WORK_DIR/bin:$PATH" \
    ARTEMIS_AB_BOOT_LAYOUT=1 \
    ARTEMIS_RAUC_BOOTLOADER=custom \
    ARTEMIS_BOOTSEL_DEVICE=/dev/test-selector \
    ARTEMIS_RAUC_BOOTFS_0_DEVICE=/dev/test-boot-a \
    ARTEMIS_RAUC_BOOTFS_1_DEVICE=/dev/test-boot-b \
    bash "$REPO_ROOT/build/scripts/configure_rauc.sh" "$ROOT_DIR"
}

configure
configure

HEALTH="$ROOT_DIR/usr/local/sbin/artemis_rauc_boot_health"
UNIT="$ROOT_DIR/etc/systemd/system/artemis-rauc-mark-good.service"
test -x "$HEALTH"
cmp "$HEALTH" "$REPO_ROOT/build/rootfs/usr/local/sbin/artemis_rauc_boot_health"
cmp "$UNIT" "$REPO_ROOT/build/rootfs/etc/systemd/system/artemis-rauc-mark-good.service"
test -L "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/artemis-rauc-mark-good.service"
grep -qxF 'ExecStart=/usr/local/sbin/artemis_rauc_boot_health' "$UNIT"
grep -qxF 'TimeoutStartSec=240' "$UNIT"
grep -qxF 'Wants=artemis-kiosk.service' "$UNIT"
if grep -q '^Requires=.*artemis-kiosk' "$UNIT"; then
  printf 'Health gate must still execute when the kiosk fails\n' >&2
  exit 1
fi
if grep -q 'ExecStart=.*rauc status mark-good' "$UNIT"; then
  printf 'Unconditional boot acceptance has returned\n' >&2
  exit 1
fi
bash -n "$ROOT_DIR/usr/lib/rauc/artemis-rpi-firmware-boot"
printf 'configure_rauc health gate installation tests passed\n'

ARTEMIS_BUILD_PROFILE=sd-production configure
grep -qxF 'BOOTFS_MOUNT_OPTIONS=ro,noatime' "$ROOT_DIR/etc/artemis/boot-ab.conf"
grep -qF 'mount -o "${BOOTFS_MOUNT_OPTIONS:-defaults}"' "$ROOT_DIR/usr/local/bin/artemis_mount_active_bootfs"
bash -n "$ROOT_DIR/usr/local/bin/artemis_mount_active_bootfs"
# Exercise generated selector functions without invoking their command dispatcher.
python3 - "$ROOT_DIR/usr/lib/rauc/artemis-rpi-firmware-boot" "$WORK_DIR/functions.sh" <<'PY'
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
start = text.index('slot_to_partition()')
end = text.index('case "${1:-}" in')
Path(sys.argv[2]).write_text(text[start:end])
PY
(
  BOOTFS_0_PARTITION=2
  BOOTFS_1_PARTITION=3
  . "$WORK_DIR/functions.sh"
  mkdir -p "$WORK_DIR/selector"
  printf '[all]\nboot_partition=2\n[tryboot]\nboot_partition=3\n' > "$WORK_DIR/selector/autoboot.txt"
  cp "$WORK_DIR/selector/autoboot.txt" "$WORK_DIR/original.txt"
  write_autoboot_for_primary "$WORK_DIR/selector" rootfs.0
  cmp "$WORK_DIR/original.txt" "$WORK_DIR/selector/autoboot.txt"
  write_autoboot_for_primary "$WORK_DIR/selector" rootfs.1
  test "$(get_primary_from_mount "$WORK_DIR/selector")" = rootfs.1
)
printf 'SD boot mount and selector tests passed\n'
