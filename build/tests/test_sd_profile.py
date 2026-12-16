import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

BUILD = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sd_profile', BUILD / 'scripts/configure_sd_profile.py')
sd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sd)


class SDProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        generator = self.root / 'usr/lib/systemd/system-generators/zram-generator'
        generator.parent.mkdir(parents=True)
        generator.write_text('#!/bin/sh\n')
        generator.chmod(0o755)
        (self.root / 'etc/artemis').mkdir(parents=True)
        (self.root / 'etc/passwd').write_text('lite:x:1001:1002::/home/lite:/bin/bash\n')
        (self.root / 'etc/artemis/boot-ab.conf').write_text('BOOTFS_MOUNT_OPTIONS=ro,noatime\n')
        (self.root / 'etc/fstab').write_text(
            '/dev/root / ext4 ro,noatime 0 1\n'
            'LABEL=ARTEMIS-DATA /data ext4 defaults,nofail 0 2\n'
            '/data/system/log /var/log none bind,nofail,x-systemd.requires-mounts-for=/data 0 0\n'
            '/data/system/bluetooth /var/lib/bluetooth none bind,nofail,x-systemd.requires-mounts-for=/data 0 0\n'
            '/var/swap none swap sw 0 0\n')
        self.env = patch.dict(os.environ, {'ARTEMIS_IMAGE_USER': 'lite', 'ARTEMIS_DATA_ROOT': '/data/artemis'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_policy_idempotence_and_validation(self):
        sd.configure(self.root)
        first = (self.root / 'etc/fstab').read_text()
        sd.configure(self.root)
        self.assertEqual(first, (self.root / 'etc/fstab').read_text())
        sd.configure(self.root, check=True)
        self.assertNotIn('nofail', first)
        self.assertNotIn('/var/swap', first)
        self.assertIn('data=ordered,commit=5,errors=remount-ro 0 2', first)
        self.assertIn('uid=1001,gid=1002', first)
        self.assertIn('tmpfs /var/log', first)
        self.assertEqual(os.readlink(self.root / 'etc/systemd/system-generators/rpi-swap-generator'), '/dev/null')
        self.assertFalse((self.root / 'etc/systemd/system-generators/zram-generator').is_symlink())
        self.assertFalse((self.root / 'etc/systemd/system/swap.target').is_symlink())
        (self.root / 'etc/systemd/system/apt-daily.timer').unlink()
        with self.assertRaisesRegex(ValueError, 'masked'):
            sd.configure(self.root, check=True)

    def test_migrates_previous_masks_and_rejects_regression(self):
        for name in sd.RAM_SWAP_PATHS:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to('/dev/null')
        sd.configure(self.root)
        sd.configure(self.root, check=True)
        for name in sd.RAM_SWAP_PATHS:
            path = self.root / name
            self.assertFalse(path.is_symlink())
            path.symlink_to('/dev/null')
            with self.assertRaisesRegex(ValueError, 'unmasked'):
                sd.configure(self.root, check=True)
            path.unlink()

    def test_rejects_disk_backed_zram_regression(self):
        sd.configure(self.root)
        config = self.root / 'etc/systemd/zram-generator.conf.d/90-artemis-sd.conf'
        config.write_text(config.read_text() + 'writeback-device=/dev/loop0\n')
        with self.assertRaisesRegex(ValueError, 'policy mismatch'):
            sd.configure(self.root, check=True)

    def test_requires_zram_generator(self):
        (self.root / 'usr/lib/systemd/system-generators/zram-generator').unlink()
        with self.assertRaisesRegex(ValueError, 'requires systemd-zram-generator'):
            sd.configure(self.root)

    def test_installs_and_validates_early_boot_diagnostics(self):
        sd.configure(self.root)
        helper = self.root / 'usr/local/sbin/artemis-boot-debug'
        self.assertTrue(os.access(helper, os.X_OK))
        helper.unlink()
        with self.assertRaisesRegex(ValueError, 'boot diagnostics mismatch'):
            sd.configure(self.root, check=True)
        sd.configure(self.root)
        link = self.root / 'etc/systemd/system/data.mount.wants/artemis-boot-debug.service'
        link.unlink()
        with self.assertRaisesRegex(ValueError, 'must start with data.mount'):
            sd.configure(self.root, check=True)
        sd.configure(self.root)
        sd.configure(self.root, check=True)

    def test_detects_mount_regression(self):
        sd.configure(self.root)
        fstab = self.root / 'etc/fstab'
        fstab.write_text(fstab.read_text().replace('rw,noatime,data=ordered', 'rw,nofail,data=ordered'))
        with self.assertRaisesRegex(ValueError, 'policy mismatch'):
            sd.configure(self.root, check=True)

    def test_rejects_writable_root(self):
        fstab = self.root / 'etc/fstab'
        fstab.write_text(fstab.read_text().replace('ro,noatime', 'rw,noatime'))
        with self.assertRaisesRegex(ValueError, 'read-only root'):
            sd.configure(self.root)

    def test_preserves_usb_transfer_configuration(self):
        config = self.root / 'etc/artemis/usb-transfer.conf'
        content = 'BACKING_FILE=/data/artemis/usb/transfer.img\n'
        config.write_text(content)
        sd.configure(self.root)
        sd.configure(self.root, check=True)
        self.assertEqual(config.read_text(), content)

    def test_default_profile_is_noop(self):
        with patch.dict(os.environ, {'ARTEMIS_BUILD_PROFILE': 'default'}):
            subprocess.run([str(BUILD / 'scripts/configure_sd_profile.py'), '/nonexistent'], check=True)

    def test_cli_preserves_usb_defaults_and_size_overrides(self):
        # Execute the real option parser and profile selection, stopping before
        # image access. Capture effective state rather than just matching text.
        source = (BUILD / 'build_image.sh').read_text()
        source = source.split('[ -n "$INPUT_IMAGE" ] ||', 1)[0]
        source = source.replace('SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"',
                                f'SCRIPT_DIR="{BUILD}"', 1)
        source += '\nprintf "usb-size=%s\\n" "$ARTEMIS_USB_TRANSFER_SIZE"\n'
        for args, expected in (
            (['--profile', 'sd-production'], '2G'),
            (['--profile', 'sd-production', '--usb-transfer-size', '4G'], '4G'),
            (['--usb-transfer-size', '4G', '--profile', 'sd-production'], '4G'),
            (['--profile', 'sd-production', '--no-usb-transfer'], ''),
        ):
            env = {k: v for k, v in os.environ.items() if not k.startswith('ARTEMIS_')}
            result = subprocess.run(['bash', '-c', source, 'test', *args], env=env,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), f'usb-size={expected}')

    def test_cli_conflicts_are_rejected_before_image_access(self):
        for flag in ('--writable-root', '--single-rootfs', '--no-data-partition', '--no-resize'):
            args = [flag]
            for profile in (['--profile', 'sd-production'] + args, args + ['--profile', 'sd-production']):
                result = subprocess.run(['bash', str(BUILD / 'build_image.sh'), *profile], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('sd-production conflicts with', result.stderr)


if __name__ == '__main__':
    unittest.main()
