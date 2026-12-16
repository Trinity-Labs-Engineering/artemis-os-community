#!/usr/bin/env bash
# Install the digest-checked firmware helper and its narrow sudo rule on a live device.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run this script with sudo." >&2
  exit 1
fi
if [ "$#" -ne 1 ]; then
  echo "Usage: sudo $0 LAUNCHPAD_USER" >&2
  exit 2
fi
user="$1"
case "$user" in
  ''|-*|*[!a-zA-Z0-9_-]*) echo "Invalid Launchpad user." >&2; exit 2 ;;
esac
id -u -- "$user" >/dev/null
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
source_helper="$script_dir/../rootfs/usr/local/sbin/artemis-usb-transfer"
[ -f "$source_helper" ] || { echo "Firmware helper source not found." >&2; exit 1; }
bash -n "$source_helper"

helper_tmp="$(mktemp /usr/local/sbin/.artemis-usb-transfer.XXXXXX)"
policy_tmp="$(mktemp /etc/sudoers.d/.artemis-firmware-flash.XXXXXX)"
trap 'rm -f "$helper_tmp" "$policy_tmp"' EXIT
install -m 0755 -o root -g root "$source_helper" "$helper_tmp"
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/artemis-usb-transfer %s *\n' \
  "$user" flash-firmware-bin "$user" flash-firmware-elf > "$policy_tmp"
chown root:root "$policy_tmp"
chmod 0440 "$policy_tmp"
visudo -cf "$policy_tmp"
mv -f "$helper_tmp" /usr/local/sbin/artemis-usb-transfer
mv -f "$policy_tmp" /etc/sudoers.d/022-artemis-firmware-flash
printf 'Firmware helper and sudo rule installed for %s. Retry the firmware update in Launchpad.\n' "$user"
