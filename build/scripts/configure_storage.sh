#!/usr/bin/env bash
set -euo pipefail

root="${1:?missing image root}"
disk="${2:?missing factory disk}"
src="$(dirname "$0")/../storage"
units="$root/etc/systemd/system"
python3 -B "$src/factory.py" create "$root" "$disk"
install -D -m 0644 "$src/storage.py" "$root/usr/local/lib/artemis/storage.py"
install -D -m 0755 "$src/provision.py" "$root/usr/local/lib/artemis/provision.py"
install -D -m 0755 "$src/hook" "$root/etc/initramfs-tools/hooks/artemis-storage"
install -D -m 0755 "$src/local-premount" "$root/etc/initramfs-tools/scripts/local-premount/artemis-storage"
install -D -m 0644 "$src/artemis-storage.service" "$units/artemis-storage.service"
mkdir -p "$units/multi-user.target.wants"
ln -sfn ../artemis-storage.service "$units/multi-user.target.wants/artemis-storage.service"

for unit in artemis-kiosk artemis-usb-transfer; do
  mkdir -p "$units/$unit.service.d"
  cat > "$units/$unit.service.d/storage.conf" <<'EOF'
[Unit]
Requires=artemis-storage.service
After=artemis-storage.service
EOF
done
# Keep Wants= for legacy USB installations, including their recovery UI.
cat >> "$units/artemis-kiosk.service.d/storage.conf" <<'EOF'

[Service]
ExecStartPre=+/bin/sh -c 'test ! -e /run/artemis-storage-usb || systemctl is-active --quiet artemis-usb-transfer.service'
EOF
