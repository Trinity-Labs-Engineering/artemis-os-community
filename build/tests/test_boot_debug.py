"""Check trial capture, quiet primary boots, and diagnostic failure handling."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
CAPTURE = (REPO / 'build/rootfs/usr/local/sbin/artemis-boot-debug').read_text()


class BootDebugTests(unittest.TestCase):
    def run_capture(self, *, data_mounted=True, selector='trial', previous=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        commands = root / 'bin'
        commands.mkdir()
        backend = commands / 'boot-selector'
        backend.write_text('''#!/bin/sh
test "$1" = get-primary || exit 99
case "$BOOT_DEBUG_TEST_SELECTOR" in
  primary) echo rootfs.1 ;;
  unavailable) exit 1 ;;
  accepted)
    if test -e "$BOOT_DEBUG_TEST_COUNT"; then
      echo rootfs.1
    else
      touch "$BOOT_DEBUG_TEST_COUNT"
      echo rootfs.0
    fi ;;
  *) echo rootfs.0 ;;
esac
''')
        backend.chmod(0o755)
        for name, body in {
            'mountpoint': 'exit ' + ('0' if data_mounted else '1'),
            'sleep': 'exit 0',
            # A failed journal query must not prevent recording mount/job errors.
            'journalctl': 'echo journal-unavailable >&2; exit 1',
            'systemctl': 'echo failed-mount-job; exit 1',
            'findmnt': 'echo required-data-mounted',
            'sync': 'exit 0',
        }.items():
            path = commands / name
            path.write_text('#!/bin/sh\n' + body + '\n')
            path.chmod(0o755)
        data = root / 'data'
        if previous:
            (data / 'latest').mkdir(parents=True)
            (data / 'latest/00.log').write_text('previous trial')
        script = root / 'capture'
        cmdline = root / 'cmdline'
        cmdline.write_text('root=/dev/test rauc.slot=rootfs.1 ro\n')
        script.write_text(CAPTURE.replace('/data/rauc/boot-debug', str(data))
                          .replace('/proc/cmdline', str(cmdline))
                          .replace('/usr/lib/rauc/artemis-rpi-firmware-boot', str(backend)))
        result = subprocess.run(['bash', str(script)], capture_output=True, text=True,
                                env={**os.environ, 'PATH': f'{commands}:' + os.environ['PATH'],
                                     'LAUNCHPAD_APP_LOG_DIR': str(root / 'missing-logs'),
                                     'BOOT_DEBUG_TEST_SELECTOR': selector,
                                     'BOOT_DEBUG_TEST_COUNT': str(root / 'selector-count')},
                                timeout=10)
        return result, data

    def test_primary_boot_does_not_create_logs(self):
        result, data = self.run_capture(selector='primary')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(data.exists())

    def test_rollback_to_primary_preserves_previous_trial_report(self):
        result, data = self.run_capture(selector='primary', previous=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((data / 'latest/00.log').read_text(), 'previous trial')

    def test_capture_stops_after_trial_acceptance(self):
        result, data = self.run_capture(selector='accepted')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.name for p in data.glob('*/*.log')], ['00.log'])

    def test_unreadable_selector_still_captures_failure(self):
        result, data = self.run_capture(selector='unavailable')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(data.glob('*/*.log'))), 7)

    def test_missing_data_mount_never_writes_into_root(self):
        result, data = self.run_capture(data_mounted=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(data.exists())

    def test_failed_journal_and_missing_app_logs_still_save_snapshots(self):
        result, data = self.run_capture(previous=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = sorted(data.glob('*/*.log'))
        self.assertEqual(len(logs), 7)
        self.assertFalse(list(data.glob('*/*.tmp')))
        self.assertEqual([log.stem for log in logs], [f'{n:02d}' for n in range(7)])
        for log in logs:
            contents = log.read_text()
            self.assertIn('failed-mount-job', contents)
            self.assertIn('required-data-mounted', contents)
            self.assertIn('journal-unavailable', contents)
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()
