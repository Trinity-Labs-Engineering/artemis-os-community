"""Exercise ownership, flush and recovery ordering without real mounts or USB."""
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / 'rootfs/usr/local/sbin/artemis-usb-transfer'

DOUBLES = r'''
BACKING_FILE="$2/transfer.img"
MOUNT_POINT="$2/user-files"
MOUNT_UID=1001
MOUNT_GID=1001
TRACE="$2/trace"
MOUNTED=0
USB_ACTIVE=0
LOOP_BUSY=0
FSCK_STATUS=0
BUSY=0
SYNC_USER_FAIL=0
SYNC_BACKING_FAIL=0
DETACH_FAIL=0
require_root() { :; }
load_config() { :; }
with_lock() { :; }
event() { printf '%s\n' "$1" >> "$TRACE"; }
usb_mode_active() { [ "$USB_ACTIVE" = 1 ]; }
mountpoint() { [ "$MOUNTED" = 1 ]; }
mount_is_local_transfer() { [ "$MOUNTED" = 1 ]; }
wait_for_loop_release() { [ "$LOOP_BUSY" = 0 ]; }
sync() {
  if [ "$2" = "$MOUNT_POINT" ]; then
    event sync-user
    return "$SYNC_USER_FAIL"
  fi
  [ "$2" = "$BACKING_FILE" ] || exit 99
  event sync-backing
  return "$SYNC_BACKING_FAIL"
}
umount() { event unmount; [ "$BUSY" = 0 ] || return 1; MOUNTED=0; }
fsck.exfat() { event fsck; return "$FSCK_STATUS"; }
mount() { event mount; MOUNTED=1; }
ensure_user_directories() { event directories; }
create_gadget() { event export; }
remove_gadget() { event detach; [ "$DETACH_FAIL" = 0 ] || return 1; USB_ACTIVE=0; }
'''


class USBTransferTests(unittest.TestCase):
    def run_helper(self, scenario):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'transfer.img').touch()
            source = HELPER.read_text().split('case "${1:-}" in', 1)[0]
            (root / 'functions.sh').write_text(source)
            result = subprocess.run(
                ['bash', '-c', 'set -euo pipefail\n. "$1"\n' + DOUBLES + scenario,
                 'test', str(root / 'functions.sh'), tmp], capture_output=True, text=True)
            trace = root / 'trace'
            events = trace.read_text().splitlines() if trace.exists() else []
            return result, events

    def test_rollback_only_reboots_after_selecting_good_alternate(self):
        scenario = r"""
LOCK_FILE="$2/transfer.lock"
FIRMWARE_LOCK_FILE="$2/firmware.lock"
rauc() {
  if [[ $2 == mark-active ]]; then
    event "select $3"
    return "$MARK_RESULT"
  fi
  printf '{"booted":"rootfs.0","slots":[{"rootfs.1":{"class":"rootfs","boot_status":"%s","slot_status":{"status":"%s"}}}]}\n' "$STATE" "$INSTALL"
}
reboot_command() { event reboot; }
STATE=good INSTALL=ok MARK_RESULT=0
"""
        for overrides, slot, expected in [
            ("", "rootfs.1", ["select rootfs.1", "reboot"]),
            ("", "rootfs.0", []),
            ("STATE=bad", "rootfs.1", []),
            ("INSTALL=failed", "rootfs.1", []),
            ("USB_ACTIVE=1", "rootfs.1", []),
            ("MARK_RESULT=1", "rootfs.1", ["select rootfs.1"]),
        ]:
            with self.subTest(overrides=overrides, slot=slot):
                result, events = self.run_helper(scenario + overrides + "\nrollback_command " + slot)
                self.assertEqual(events, expected, result.stderr)
                self.assertEqual(result.returncode == 0, "reboot" in expected)

    def test_enable_flushes_both_filesystems_and_checks_before_export(self):
        result, events = self.run_helper('MOUNTED=1\nenable_command')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(events, ['sync-user', 'unmount', 'sync-backing', 'fsck', 'sync-backing', 'export'])

    def test_busy_mount_and_flush_failures_prevent_export(self):
        for failure in ('BUSY=1', 'SYNC_USER_FAIL=1', 'SYNC_BACKING_FAIL=1'):
            with self.subTest(failure=failure):
                result, events = self.run_helper(f'MOUNTED=1\n{failure}\nenable_command')
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('export', events)
                self.assertNotIn('fsck', events)

    def test_recovery_detaches_usb_before_check_and_remount(self):
        for status in (0, 1):
            result, events = self.run_helper(f'USB_ACTIVE=1\nFSCK_STATUS={status}\ndisable_command')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(events, ['detach', 'sync-backing', 'sync-backing', 'fsck', 'sync-backing', 'mount', 'directories'])

    def test_unrepairable_volume_is_neither_mounted_nor_exported(self):
        for command in ('disable_command', 'enable_command'):
            result, events = self.run_helper(f'FSCK_STATUS=4\n{command}')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('exFAT check failed', result.stderr)
            self.assertNotIn('mount', events)
            self.assertNotIn('export', events)

    def test_active_usb_blocks_already_mounted_local_path(self):
        result, events = self.run_helper('MOUNTED=1\nUSB_ACTIVE=1\nmount_local')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('USB LUN is active', result.stderr)
        self.assertEqual(events, [])

    def test_other_loop_owner_blocks_repair(self):
        result, events = self.run_helper('LOOP_BUSY=1\nmount_local')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('local loop device', result.stderr)
        self.assertEqual(events, [])

    def test_detach_failure_blocks_repair_and_mount(self):
        result, events = self.run_helper('USB_ACTIVE=1\nDETACH_FAIL=1\ndisable_command')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(events, ['detach'])

    def test_existing_local_mount_is_idempotent(self):
        result, events = self.run_helper('MOUNTED=1\nmount_local')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(events, ['directories'])


if __name__ == '__main__':
    unittest.main()
