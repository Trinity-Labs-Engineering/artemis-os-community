#!/usr/bin/env bash
# Run only on a just-built, detached image. Preserve both slot UUIDs and labels.
set -euo pipefail
image=${1:?missing factory image}
[[ -f $image && ! -L $image && -z $(losetup -j "$image") ]]
dir=$(mktemp -d)
disk=
cleanup() {
  for mount in "$dir/b" "$dir/a"; do
    if mountpoint -q "$mount"; then umount "$mount"; fi
  done
  if [[ -n $disk ]]; then losetup -d "$disk"; fi
  rmdir "$dir/a" "$dir/b" "$dir"
}
trap cleanup EXIT
mkdir "$dir/a" "$dir/b"
disk=$(losetup --find --show --partscan "$image")
udevadm settle --timeout=15
for spec in 2:ARTBOOT-A 3:ARTBOOT-B 5:ARTEMIS-ROOT-A 6:ARTEMIS-ROOT-B; do
  [[ $(blkid -p -s LABEL -o value "${disk}p${spec%:*}") == "${spec#*:}" ]]
done
mount -o ro,noload "${disk}p5" "$dir/a"
mount "${disk}p6" "$dir/b"
[[ -f $dir/a/etc/artemis/boot-ab.conf && ! -e $dir/b/etc ]]
rsync -aHAXxS --numeric-ids "$dir/a/" "$dir/b/"
cmp "$dir/"{a,b}/etc/artemis/boot-ab.conf
cmp "$dir/"{a,b}/etc/artemis/build-profile
if [[ -f $dir/a/etc/artemis/storage.json ]]; then
  cmp "$dir/"{a,b}/etc/artemis/storage.json
  cmp "$dir/"{a,b}/etc/artemis/storage-epoch
  cmp "$dir/"{a,b}/usr/local/lib/artemis/storage.py
fi
umount "$dir/b" "$dir/a"
mount -o ro "${disk}p2" "$dir/a"
mount "${disk}p3" "$dir/b"
rsync -rc --delete "$dir/a/" "$dir/b/"
diff -qr "$dir/a" "$dir/b"
