"""Exercise partition discovery with kernel metadata and no udev daemon.

Run as root to include a real A/B image conversion in a private /dev namespace:
    sudo python3 build/tests/test_image_partitions.py
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]


class ImagePartitionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="artemis-partitions-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.devices = self.work / "dev"
        self.devices.mkdir()
        self.sysfs = self.work / "sys"
        self.sysfs.mkdir()
        self.loop = self.devices / "loop7"
        self.library = self.work / "lib.sh"
        self.library.write_text((REPO_ROOT / "build/scripts/lib.sh").read_text().replace(
            "/sys/class/block", str(self.sysfs)))
        self.fixture = self.work / "fixture.sh"
        # Files stand in for block nodes; all production discovery, validation
        # and retry logic runs unchanged. This suite requires no root access.
        self.fixture.write_text('''
[() {
  if [[ $# == 3 && $1 == -b ]]; then
    [[ -f $2 ]] && [[ $(head -c 6 "$2") == block: ]]
  else
    builtin [ "$@"
  fi
}
id() { if [[ $* == -u ]]; then printf '0\\n'; else command id "$@"; fi; }
stat() {
  if [[ $1 == -Lc && $2 == %t:%T ]]; then
    local value
    value=$(cat "${@: -1}") || return 1
    printf '%s\\n' "${value#block:}"
  else command stat "$@"; fi
}
mknod() {
  if [[ ${FAIL_MKNOD:-0} == 1 ]]; then return 1; fi
  [[ $1 == -m ]] && shift 2
  printf 'block:%x:%x' "$3" "$4" > "$1"
}
sleep() {
  printf 'sleep\\n' >> "$FIXTURE_WORK/retries"
  if [[ -f $FIXTURE_WORK/publish-later ]]; then
    mkdir -p "$FIXTURE_WORK/sys/loop7p1"
    printf '1\\n' > "$FIXTURE_WORK/sys/loop7p1/partition"
    printf '259:6\\n' > "$FIXTURE_WORK/sys/loop7p1/dev"
    rm "$FIXTURE_WORK/publish-later"
  fi
}
''')

    def kernel_partition(self, number=1, device="259:6"):
        partition = self.sysfs / f"loop7p{number}"
        partition.mkdir()
        (partition / "partition").write_text(f"{number}\n")
        (partition / "dev").write_text(f"{device}\n")

    def run_shell(self, command, **environment):
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail; . "$1"; . "$2"; ' + command,
             "fixture", str(self.library), str(self.fixture), str(self.loop)],
            env={**os.environ, "FIXTURE_WORK": str(self.work), **environment},
            capture_output=True, text=True, timeout=10,
        )

    def test_kernel_partition_without_udev_node_is_usable(self):
        self.kernel_partition()
        result = self.run_shell('partition_path "$3" 1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.loop) + "p1")
        self.assertEqual(Path(result.stdout.strip()).read_text(), "block:103:6")

    def test_repartitioning_replaces_a_stale_device_number(self):
        self.kernel_partition()
        node = Path(str(self.loop) + "p1")
        node.write_text("block:103:4")
        result = self.run_shell('partition_path "$3" 1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(node.read_text(), "block:103:6")

    def test_current_node_is_reused_without_mknod(self):
        self.kernel_partition()
        node = Path(str(self.loop) + "p1")
        node.write_text("block:103:6")
        result = self.run_shell('partition_path "$3" 1', FAIL_MKNOD="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(node))

    def test_stale_node_without_kernel_partition_is_rejected(self):
        Path(str(self.loop) + "p1").write_text("block:103:4")
        result = self.run_shell('partition_path "$3" 1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_missing_partition_does_not_fall_back_to_another_whole_loop(self):
        Path(str(self.loop) + "1").write_text("block:7:47")
        result = self.run_shell('partition_path "$3" 1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_existing_regular_file_is_not_overwritten(self):
        self.kernel_partition()
        node = Path(str(self.loop) + "p1")
        node.write_text("unrelated file")
        result = self.run_shell('partition_path "$3" 1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(node.read_text(), "unrelated file")

    def test_wait_handles_delayed_kernel_partition_publication(self):
        (self.work / "publish-later").touch()
        result = self.run_shell('wait_for_partitions "$3" 1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.work / "retries").exists())
        self.assertTrue(Path(str(self.loop) + "p1").exists())

    def test_wait_for_missing_partition_is_bounded(self):
        result = self.run_shell('wait_for_partitions "$3" 1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partition", result.stderr)
        self.assertLessEqual(len((self.work / "retries").read_text().splitlines()), 50)

    def test_failed_node_creation_never_returns_a_stale_path(self):
        self.kernel_partition()
        Path(str(self.loop) + "p1").write_text("block:103:4")
        result = self.run_shell('partition_path "$3" 1', FAIL_MKNOD="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


@unittest.skipUnless(os.geteuid() == 0, "real loop-device regression requires root")
class AbBootLayoutIntegrationTests(unittest.TestCase):

    def test_factory_growth_and_retry(self):
        for command in ('unshare', 'losetup', 'parted', 'mkfs.ext4', 'e2fsck', 'resize2fs', 'udevadm'):
            if not shutil.which(command):
                self.skipTest(f'missing {command}')
        if subprocess.run(['unshare', '-m', 'true']).returncode:
            self.skipTest('private mount namespaces unavailable')
        for interruptions in (0, 3):
            with tempfile.TemporaryDirectory(prefix='artemis-factory-') as directory:
                result = subprocess.run(
                    ['unshare', '-m', '--propagation', 'private', 'python3', '-B',
                     str(REPO_ROOT/'build/tests/storage_loop.py'), directory, str(interruptions)],
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_conversion_and_remount_without_udev_partition_nodes(self):
        for command in ("unshare", "losetup", "parted", "mkfs.vfat", "mkfs.ext4",
                        "rsync", "e2fsck", "resize2fs", "e2label", "blockdev"):
            if shutil.which(command) is None:
                self.skipTest(f"{command} is required for the real image test")
        probe = subprocess.run(
            ["unshare", "--mount", "--propagation", "private", "true"],
            capture_output=True, text=True,
        )
        if probe.returncode:
            self.skipTest(f"mount namespaces unavailable: {probe.stderr.strip()}")

        with tempfile.TemporaryDirectory(prefix="artemis-ab-layout-") as directory:
            work = Path(directory)
            # Source the production layout functions without running the full
            # OS/package build entrypoint. Filesystems and loop devices are real.
            source = (REPO_ROOT / "build/build_image.sh").read_text()
            functions = work / "layout.sh"
            functions.write_text(source[source.index("size_to_bytes() {"):
                                        source.index("prepare_chroot_runtime() {")])
            driver = work / "exercise.sh"
            driver.write_text(r'''
set -euo pipefail
work="$1"
scripts="$2"
. "$scripts/lib.sh"
. "$work/layout.sh"
image="$work/disk.img"
cleanup() {
  set +e
  for path in "$work/mounted/root/data" "$work/mounted/root/boot/firmware" \
              "$work/mounted/selector" "$work/mounted/root" "$work/source"; do
    mountpoint -q "$path" && umount "$path"
  done
  while read -r device; do
    [ -z "$device" ] || losetup -d "$device"
  done < <(losetup -j "$image" --output NAME --noheadings)
}
trap cleanup EXIT

# Isolate /dev from the host's udev daemon. This reproduces build chroots
# where the kernel has partitions but udev cannot publish usable nodes.
mount -t tmpfs -o mode=0755 tmpfs /dev
mknod -m 0666 /dev/null c 1 3
mknod -m 0666 /dev/zero c 1 5
mknod -m 0666 /dev/random c 1 8
mknod -m 0666 /dev/urandom c 1 9
ln -s /proc/self/fd /dev/fd
IFS=: read -r major minor < /sys/class/misc/loop-control/dev
mknod -m 0600 /dev/loop-control c "$major" "$minor"
for sysfs in /sys/class/block/loop*; do
  [[ "${sysfs##*/}" =~ ^loop[0-9]+$ ]] || continue
  IFS=: read -r major minor < "$sysfs/dev"
  mknod -m 0600 "/dev/${sysfs##*/}" b "$major" "$minor"
done
# Settling is intentionally ineffective, just as it is in the Trixie chroot.
mkdir "$work/bin"
printf '#!/bin/sh\nexit 0\n' > "$work/bin/udevadm"
chmod +x "$work/bin/udevadm"
export PATH="$work/bin:$PATH"

truncate -s 128M "$image"
parted -s "$image" mklabel msdos
parted -s "$image" mkpart primary fat32 1MiB 65MiB
parted -s "$image" mkpart primary ext4 65MiB 100%
fixture_loop="$(losetup --find --show --partscan "$image")"
[ ! -b "${fixture_loop}p1" ]
wait_for_partitions "$fixture_loop" 1 2
mkfs.vfat -F 32 "${fixture_loop}p1"
mkfs.ext4 -F "${fixture_loop}p2"
mkdir "$work/source"
mount "${fixture_loop}p1" "$work/source"
printf 'boot seed\n' > "$work/source/seed.txt"
umount "$work/source"
mount "${fixture_loop}p2" "$work/source"
printf 'root seed\n' > "$work/source/seed.txt"
umount "$work/source"
losetup -d "$fixture_loop"

# The old partition nodes remain stale across the conversion and reattach.
create_ab_boot_layout "$image" 512M 64M
bash "$scripts/mount_image.sh" "$image" "$work/mounted"
. "$work/mounted/.artemis-mount.env"
[ "$AB_BOOT_LAYOUT" = 1 ]
[ "$(cat "$ROOT_DIR/seed.txt")" = 'root seed' ]
[ "$(cat "$BOOT_DIR/seed.txt")" = 'boot seed' ]
grep -qx 'boot_partition=2' "$SELECTOR_DIR/autoboot.txt"
grep -qx 'boot_partition=3' "$SELECTOR_DIR/autoboot.txt"
[ "$(blkid -s LABEL -o value "$BOOTSEL_DEV")" = ARTBOOTSEL ]
[ "$(blkid -s LABEL -o value "$BOOT_DEV")" = ARTBOOT-A ]
[ "$(blkid -s LABEL -o value "$BOOT_B_DEV")" = ARTBOOT-B ]
[ "$(blkid -s LABEL -o value "$ROOT_DEV")" = ARTEMIS-ROOT-A ]
[ "$(blkid -s LABEL -o value "$ROOT_B_DEV")" = ARTEMIS-ROOT-B ]
[ "$(blkid -s LABEL -o value "$DATA_DEV")" = ARTEMIS-DATA ]
mount "$BOOT_B_DEV" "$work/source"
[ "$(cat "$work/source/seed.txt")" = 'boot seed' ]
umount "$work/source"
bash "$scripts/unmount_image.sh" "$work/mounted"
[ -z "$(losetup -j "$image" --output NAME --noheadings)" ]
''')
            result = subprocess.run(
                ["unshare", "--mount", "--propagation", "private", "bash",
                 str(driver), str(work), str(REPO_ROOT / "build/scripts")],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
