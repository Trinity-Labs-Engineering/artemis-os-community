"""Check user-facing build flags and artifact selection without building images."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]


def executable(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o755)


class BuildProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.trace = self.root / 'args.json'
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('ARTEMIS_')}
        self.env.update(PATH=f'{self.bin}:{os.environ["PATH"]}', TEST_TRACE=str(self.trace))
        executable(self.bin / 'sudo', '''#!/usr/bin/env python3
import json, os, sys
with open(os.environ['TEST_TRACE'], 'w') as f:
    json.dump(sys.argv[1:], f)
''')

    def test_trixie_rejects_bad_paths_before_sudo(self):
        for name, value in (("ARTEMIS_REPO_ROOT", "/"),
                            ("ARTEMIS_REPO_ROOT", "/home/ubuntu/../ubuntu/.ssh"),
                            ("ARTEMIS_TRIXIE_ROOT", "/")):
            run = subprocess.run([str(REPO / 'scripts/artemis-build-trixie'), 'true'],
                                 env={**self.env, name: value}, capture_output=True)
            self.assertEqual(run.returncode, 2)
            self.assertFalse(self.trace.exists())

    def test_trixie_shortcut_preserves_build_flags(self):
        for args in (['--sd-production'], ['--sd-production', '--use-prebuilt-plugins'],
                     ['--use-prebuilt-plugins', '--sd-production']):
            subprocess.run([str(REPO / 'scripts/artemis-build-trixie'), *args], env=self.env, check=True)
            captured = json.loads(self.trace.read_text())
            self.assertEqual(captured[captured.index('--inside') + 1:], ['./scripts/build.sh', *args])
            self.assertIn('ARTEMIS_RAUC_KEY', captured[0])
            self.assertIn('ARTEMIS_USB_GROWTH_PERCENT', captured[0])

    def test_trixie_custom_command_and_help(self):
        subprocess.run([str(REPO / 'scripts/artemis-build-trixie'), 'printf', '%s', 'two words'],
                       env=self.env, check=True)
        captured = json.loads(self.trace.read_text())
        self.assertEqual(captured[-3:], ['printf', '%s', 'two words'])
        self.trace.unlink()
        result = subprocess.run([str(REPO / 'scripts/artemis-build-trixie'), '--help'],
                                env=self.env, check=True, capture_output=True, text=True)
        self.assertIn('--sd-production', result.stdout)
        self.assertFalse(self.trace.exists())
        result = subprocess.run([str(REPO / 'scripts/artemis-build-trixie'), '--sd-production', '--typo'],
                                env=self.env, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.trace.exists())

    def fixture_build_tree(self):
        for name in ('scripts/build.sh', 'scripts/lib/build-profile.sh', 'scripts/runners/auto.sh', 'main.sh',
                     'build/config/source-lock.env', 'RELEASE_NOTES.md'):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, target)
        notes = self.root / 'RELEASE_NOTES.md'
        lines = notes.read_text().splitlines()
        lines[lines.index('# Version Number') + 1] = 'Artemis-OS 7.8.9'
        notes.write_text('\n'.join(lines))
        for name in ('ensure_juce', 'ensure_cpp_httplib', 'verify_source_lock',
                     'report_groovebox_payload_size', 'build_groovebox_audio',
                     'build_juce_services'):
            executable(self.root / f'build/scripts/{name}.sh', '#!/bin/sh\nexit 0\n')
        executable(self.bin / 'git', '#!/bin/sh\nexit 0\n')
        executable(self.bin / 'id', '#!/bin/sh\nprintf "1000\\n"\n')
        lock = (REPO / 'build/config/source-lock.env').read_text()
        base = next(line.split('=', 1)[1].strip('\'"') for line in lock.splitlines()
                    if line.startswith('ARTEMIS_LOCK_BASE_IMAGE='))
        (self.root / base).parent.mkdir(parents=True, exist_ok=True)
        (self.root / base).touch()

    def test_pipeline_names_and_usb_are_profile_specific(self):
        self.fixture_build_tree()
        for flags, profile, stem in (
            ([], 'default', 'artemis-a76-guitarix-rt-kernel-standard'),
            (['--sd-production'], 'sd-production', 'artemis-cm5-lite-sd-production'),
            (['--use-prebuilt-plugins', '--sd-production'], 'sd-production', 'artemis-cm5-lite-sd-production'),
            (['--sd-production', '--use-prebuilt-plugins'], 'sd-production', 'artemis-cm5-lite-sd-production'),
        ):
            env = dict(self.env, ARTEMIS_RAUC_KEYRING='/fixture/keyring', ARTEMIS_RAUC_CERT='/fixture/cert',
                       ARTEMIS_RAUC_KEY='/fixture/key', ARTEMIS_IMAGE_PASSWORD='fixture-only',
                       ARTEMIS_USB_GROWTH_PERCENT='035', ARTEMIS_RELEASE_CHANNEL='production')
            result = subprocess.run([str(self.root / 'main.sh'), 'auto', '-b', *flags], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            captured = json.loads(self.trace.read_text())
            self.assertIn('--auto-storage', captured)
            self.assertIn('ARTEMIS_USB_GROWTH_PERCENT=035', captured)
            self.assertEqual(captured[captured.index('--profile') + 1], profile)
            self.assertEqual(captured[captured.index('--output') + 1], f'build/output/{stem}.img')
            bundle = 'artemis_os_standard_V7.8.9.raucb' if profile == 'default' else 'artemis_os_sd_V7.8.9.raucb'
            self.assertEqual(captured[captured.index('--rauc-bundle-output') + 1], f'build/output/{bundle}')
            self.assertEqual(captured[captured.index('--usb-transfer-size') + 1], '4G')
            self.assertEqual('--writable-root' in captured, profile == 'default')
            for option, value in (('--rauc-keyring', '/fixture/keyring'), ('--rauc-cert', '/fixture/cert'),
                                  ('--rauc-key', '/fixture/key'),
                                  ('--release-channel', 'production')):
                self.assertEqual(captured[captured.index(option) + 1], value)

    def test_invalid_percent_rejected_before_build(self):
        self.fixture_build_tree()
        for value in ('101', '-1', '1.2', '', '0x10', '1+1'):
            result = subprocess.run([str(self.root / 'scripts/build.sh')],
                                    env=dict(self.env, ARTEMIS_USB_GROWTH_PERCENT=value),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn('ARTEMIS_USB_GROWTH_PERCENT', result.stderr)
            self.assertFalse(self.trace.exists())

    def test_sd_uses_external_signing_key_and_no_password_argument(self):
        self.fixture_build_tree()
        result = subprocess.run([str(self.root / 'scripts/build.sh'), '--sd-production'],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        captured = json.loads(self.trace.read_text())
        self.assertNotIn('--password', captured)
        for option, value in (
            ('--rauc-keyring', 'build/keyring/rauc-dev.cert.pem'),
            ('--rauc-cert', 'build/keyring/rauc-dev.cert.pem'),
            ('--rauc-key', str(Path.home() / '.config/artemis/signing/rauc-dev.key.pem')),
            ('--release-channel', 'development'),
            ('--profile', 'sd-production'),
        ):
            self.assertEqual(captured[captured.index(option) + 1], value)


if __name__ == '__main__':
    unittest.main()
