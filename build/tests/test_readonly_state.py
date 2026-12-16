"""Exercise read-only logind state and migration onto an existing data partition."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[1]
PREPARE = BUILD / 'rootfs/usr/local/sbin/artemis_prepare_readonly_state'


class ReadonlyStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.root = self.work / 'root'
        self.bin = self.work / 'bin'
        self.bin.mkdir()
        for name, body in {
            'id': 'if [ "$1" = -u ]; then echo 0; else exec /usr/bin/id "$@"; fi',
            'chroot': 'exit 0',
            'chown': 'exit 0',
            'mountpoint': 'exit 0',
        }.items():
            self.stub(name, body)
        self.env = {**os.environ, 'PATH': f'{self.bin}:' + os.environ['PATH'],
                    'ARTEMIS_IMAGE_USER': 'dev', 'ARTEMIS_DATA_ROOT': '/data/artemis',
                    'ARTEMIS_IMAGE_BOOT_DIR': str(self.root / 'boot/firmware'),
                    'ARTEMIS_REQUIRE_DATA_PARTITION': '1'}

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def configure(self, readonly):
        if not self.root.exists():
            for path in ('etc', 'boot/firmware', 'home/dev', 'data'):
                (self.root / path).mkdir(parents=True)
            (self.root / 'etc/fstab').write_text(
                '/dev/root / ext4 rw,noatime 0 1\n'
                'LABEL=ARTEMIS-DATA /data ext4 defaults 0 2\n')
            (self.root / 'boot/firmware/cmdline.txt').write_text('root=/dev/root rw resize\n')
        # The real builder is root and can rewrite its 0440 sudoers file.
        # Restore owner-write for this unprivileged fixture before a second run.
        sudoers = self.root / 'etc/sudoers.d/010-artemis-no-lecture'
        if sudoers.exists():
            sudoers.chmod(0o644)
        result = subprocess.run(['bash', str(BUILD / 'scripts/configure_readonly_root.sh'), str(self.root)],
                                env={**self.env, 'ARTEMIS_READONLY_ROOT': str(int(readonly))},
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_device_ids_are_not_inherited_from_package_install(self):
        self.configure(False)
        machine = self.root / 'etc/machine-id'
        dbus = self.root / 'var/lib/dbus/machine-id'
        for readonly in (True, False):
            for target in (machine, dbus):
                target.unlink(missing_ok=True)
                target.write_text('a' * 32 + '\n')
            self.configure(readonly)
            self.assertFalse(machine.is_symlink())
            self.assertEqual(machine.read_text(), 'uninitialized\n')
            self.assertEqual(os.readlink(dbus), '/etc/machine-id')

    def prepare(self):
        data = self.work / 'existing-data'
        data.mkdir(exist_ok=True)
        source = PREPARE.read_text().replace('/data', str(data))
        result = subprocess.run(['bash', '-c', source], env=self.env, capture_output=True, text=True)
        return result, data / 'system/systemd-linger'

    def test_existing_data_is_migrated_and_linger_markers_are_preserved(self):
        result, state = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state.stat().st_mode & 0o777, 0o755)
        marker = state / 'dev'
        marker.write_bytes(b'existing linger state')
        modified = marker.stat().st_mtime_ns
        result, _ = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(marker.read_bytes(), b'existing linger state')
        self.assertEqual(marker.stat().st_mtime_ns, modified)

    def test_refuses_to_seed_without_mounted_data(self):
        self.stub('mountpoint', 'exit 1')
        result, state = self.prepare()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(state.exists())

    def test_readonly_image_orders_source_preparation_before_required_mount(self):
        self.configure(True)
        fstab = (self.root / 'etc/fstab').read_text()
        self.configure(True)
        self.assertEqual((self.root / 'etc/fstab').read_text(), fstab)
        self.assertIn('/data/system/systemd-linger /var/lib/systemd/linger none bind,', fstab)
        self.assertIn('x-systemd.requires=artemis-readonly-state.service', fstab)
        self.assertTrue((self.root / 'var/lib/systemd/linger').is_dir())
        # A bundle cannot rely on newly populated paths in the image's /data.
        self.assertFalse((self.root / 'data/system/systemd-linger').exists())
        self.assertTrue(os.access(self.root / 'usr/local/sbin/artemis_prepare_readonly_state', os.X_OK))
        self.assertIn('RequiresMountsFor=/var/lib/systemd/linger',
                      (self.root / 'etc/systemd/system/systemd-logind.service.d/90-artemis-readonly-state.conf').read_text())
        for unit in ('rpi-resize', 'systemd-growfs-root', 'sshswitch'):
            self.assertEqual(os.readlink(self.root / f'etc/systemd/system/{unit}.service'), '/dev/null')

    def test_default_writable_profile_does_not_get_readonly_services(self):
        self.configure(False)
        self.assertNotIn('systemd-linger', (self.root / 'etc/fstab').read_text())
        self.assertFalse((self.root / 'etc/systemd/system/rpi-resize.service').is_symlink())


if __name__ == '__main__':
    unittest.main()
