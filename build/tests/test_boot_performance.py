from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts/device' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


profile = load('boot_profile', 'profile-boot.py')
apply = load('boot_apply', 'apply-boot-performance.py')


class BootPerformanceTests(unittest.TestCase):
    def test_compare_rejects_same_boot_and_preserves_missing_measurements(self):
        before = {'bootId': 'one', 'metrics': {'ui': 20000, 'firmware': None}}
        with self.assertRaisesRegex(ValueError, 'different boot'):
            profile.compare(before, before)
        after = {'bootId': 'two', 'metrics': {'ui': 9000, 'firmware': None}}
        self.assertEqual(profile.compare(before, after), {
            'ui': {'beforeMs': 20000, 'afterMs': 9000, 'savedMs': 11000}})
        self.assertIsNone(profile.milliseconds('0'))
        self.assertIsNone(profile.milliseconds('unavailable'))
        self.assertEqual(profile.milliseconds('1920050'), 1920.05)

    def test_unit_edit_preserves_audio_dependencies_and_other_ordering(self):
        original = ('[Unit]\nBindsTo=artemis-jack.service\nAfter=artemis-jack.service\n'
                    'Before=artemis-kiosk.service another.service\n[Service]\nTimeoutStartSec=90\n'
                    'ExecStart=/usr/local/bin/audio\nRestart=on-failure\n')
        updated = apply.optimized_unit(original)
        self.assertIn('Before=another.service\n', updated)
        self.assertNotIn('artemis-kiosk', updated)
        self.assertIn('After=artemis-jack.service\n', updated)
        self.assertIn('BindsTo=artemis-jack.service\n', updated)
        self.assertEqual(updated.count('TimeoutStartSec='), 1)
        self.assertEqual(apply.optimized_unit(updated), updated)

    def test_installer_preview_apply_idempotence_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            units = root / apply.UNIT_DIR
            units.mkdir(parents=True)
            for name in apply.AUDIO_UNITS:
                (units / name).write_text('[Unit]\nBefore=artemis-kiosk.service\n[Service]\nExecStart=/bin/true\n')
            (units / apply.WAIT_UNIT).symlink_to('/usr/lib/systemd/system/systemd-networkd-wait-online.service')
            original = apply.snapshot(root)
            def invoke(*args):
                return subprocess.run([sys.executable, str(ROOT / 'scripts/device/apply-boot-performance.py'),
                                       '--root', str(root), *args], capture_output=True, text=True, timeout=3)
            self.assertEqual(invoke().returncode, 0)
            self.assertEqual(apply.snapshot(root), original)
            result = invoke('--apply')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(apply.snapshot(root), apply.plan(original))
            backups = list(root.glob('data/artemis/boot-performance/backups/*/backup.json'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(invoke('--apply').returncode, 0)
            self.assertEqual(len(list(root.glob('data/artemis/boot-performance/backups/*/backup.json'))), 1)
            result = invoke('--apply', '--restore', str(backups[0]))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(apply.snapshot(root), original)

    def test_live_guard_rejects_networkd_managed_links(self):
        result = subprocess.CompletedProcess([], 0, json.dumps({'Interfaces': [{'AdministrativeState': 'configured'}]}))
        with patch.object(apply.subprocess, 'run', return_value=result):
            with self.assertRaisesRegex(ValueError, 'networkd may manage'):
                apply.check_live_network_owner()

    def test_image_keeps_audio_healthchecks_and_rauc_acceptance(self):
        for name in apply.AUDIO_UNITS:
            text = (ROOT / 'build/rootfs/etc/artemis' / (name + '.in')).read_text()
            self.assertNotIn('Before=artemis-kiosk.service', text)
            self.assertIn('ExecStartPost=/usr/local/bin/artemis_', text)
            self.assertIn('TimeoutStartSec=15', text)
        self.assertEqual((ROOT / 'build/rootfs' / apply.UNIT_DIR / apply.WAIT_UNIT).readlink(), Path('/dev/null'))
        health = (ROOT / 'build/rootfs/etc/systemd/system/artemis-rauc-mark-good.service').read_text()
        self.assertIn('ExecStart=/usr/local/sbin/artemis_rauc_boot_health', health)
        self.assertIn('TimeoutStartSec=240', health)
