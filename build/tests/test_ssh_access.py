import contextlib
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

path = pathlib.Path(__file__).resolve().parents[1] / 'rootfs/usr/local/sbin/artemis-ssh-access'
loader = importlib.machinery.SourceFileLoader('ssh_access_helper', str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
helper = importlib.util.module_from_spec(spec)
loader.exec_module(helper)
PASSWORD = 'sixkey'


def stdin(value):
    return io.TextIOWrapper(io.BytesIO(value.encode('utf-8')), encoding='utf-8')


class SshAccessTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(helper, 'has_system_password', return_value=False))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        helper.ROOT = pathlib.Path(self.tmp.name)
        helper.DISABLED = helper.ROOT / 'disabled'
        helper.CONFIG = helper.ROOT / 'sshd.conf'
        helper.ACCOUNT_FILE = helper.ROOT / 'account'
        helper.ACCOUNT_FILE.write_text('dev\n')
        self.active = True
        self.socket_active = False
        self.fail_start = False

    def command(self, args, **kwargs):
        args = list(args)
        if args[:2] == ['systemctl', 'stop'] and args[-1] == 'ssh.service':
            self.active = False
        if args[:2] == ['systemctl', 'stop'] and args[-1] == 'ssh.socket':
            self.socket_active = False
        if args[:2] == ['systemctl', 'restart']:
            if self.fail_start:
                raise subprocess.CalledProcessError(1, args)
            self.active = True
        rc = 0 if (self.socket_active if 'ssh.socket' in args else self.active) else 3
        return subprocess.CompletedProcess(args, rc if 'is-active' in args else 0)

    def action(self, action, password=''):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['helper', action]), patch.object(sys, 'stdin', stdin(password)), patch.object(helper.subprocess, 'run', side_effect=self.command), contextlib.redirect_stdout(output):
            helper.main()
        return output.getvalue()

    def authenticate(self, password, **overrides):
        env = {'PAM_USER': 'dev', 'PAM_SERVICE': 'sshd', 'PAM_TYPE': 'auth'}
        env.update(overrides)
        with patch.dict(os.environ, env, clear=True), patch.object(sys, 'stdin', stdin(password)):
            return helper.authenticate()

    def test_local_setup_is_one_time_and_does_not_enable_ssh(self):
        self.active = False
        with patch.object(helper, 'has_system_password', return_value=False):
            self.assertIn('password_configured=0', self.action('status'))
            self.assertIn('password_configured=1', self.action('setup-password', PASSWORD))
            self.assertTrue(self.authenticate(PASSWORD, PAM_SERVICE='sudo'))
            self.assertFalse(self.authenticate(PASSWORD, PAM_SERVICE='sshd'))
            self.assertFalse(self.authenticate('wrong', PAM_SERVICE='sudo'))
            self.action('prepare')
            self.assertFalse(self.active or helper.CONFIG.exists())
            with self.assertRaises(ValueError):
                self.action('setup-password', 'different')
            self.assertEqual(helper.local_password().stat().st_mode & 0o777, 0o600)
            self.action('enable', 'different')
            self.assertFalse(helper.local_password().exists())
            self.assertTrue(self.authenticate('different', PAM_SERVICE='sudo'))

    def test_setup_respects_existing_system_password(self):
        with patch.object(helper, 'has_system_password', return_value=True):
            with self.assertRaises(ValueError):
                self.action('setup-password', PASSWORD)
            self.assertFalse(helper.local_password().exists())

    def test_disable_enable_and_authenticate(self):
        self.action('disable')
        self.assertTrue(helper.DISABLED.exists())
        self.assertIn('AllowUsers dev', helper.CONFIG.read_text())
        self.assertIn('AuthenticationMethods password', helper.CONFIG.read_text())
        self.action('enable', PASSWORD)
        self.assertFalse(helper.DISABLED.exists())
        self.assertTrue(helper.credential_path().read_bytes().startswith(b'$y$'))
        self.assertNotIn(PASSWORD.encode(), helper.credential_path().read_bytes())
        self.assertEqual(helper.credential_path().stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.authenticate(PASSWORD))
        self.assertFalse(self.authenticate(PASSWORD + 'wrong'))
        self.assertFalse(self.authenticate(PASSWORD, PAM_USER='lite'))
        self.assertTrue(self.authenticate(PASSWORD, PAM_SERVICE='sudo'))
        self.assertTrue(self.authenticate(PASSWORD, PAM_SERVICE='login'))
        self.assertFalse(self.authenticate(PASSWORD, PAM_USER='artemis-mod'))

    def test_invalid_password_keeps_ssh_disabled(self):
        self.action('disable')
        for password in ('short', '12345', 'x' * 129, 'a secure\npassword'):
            with self.subTest(password=password), self.assertRaises(ValueError):
                self.action('enable', password)
        self.assertTrue(helper.DISABLED.exists())
        self.assertFalse(helper.credential_path().exists())

    def test_start_failure_restores_disabled_marker(self):
        self.action('disable')
        self.fail_start = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.action('enable', PASSWORD)
        self.assertTrue(helper.DISABLED.exists())
        self.assertFalse(self.active)

    def test_change_password_while_enabled_and_after_restart(self):
        self.action('enable', PASSWORD)
        with self.assertRaises(ValueError):
            self.action('enable', 'short')
        self.assertTrue(self.active)
        self.assertTrue(self.authenticate(PASSWORD))
        self.action('enable', 'new secure password')
        self.assertFalse(self.authenticate(PASSWORD))
        self.assertTrue(self.authenticate('new secure password'))
        self.action('prepare')  # boot preparation reads the persisted files
        self.assertIn('enabled=1', self.action('status'))
        self.assertFalse(self.authenticate(PASSWORD))
        self.assertTrue(self.authenticate('new secure password'))

    def test_status_reports_live_service_even_with_disabled_marker(self):
        helper.DISABLED.touch()
        status = self.action('status')
        self.assertIn('enabled=1', status)
        self.assertIn('disabled_on_boot=1', status)
        self.active = False
        self.socket_active = True
        self.assertIn('enabled=1', self.action('status'))
        self.socket_active = False
        self.assertIn('enabled=0', self.action('status'))

    def test_status_failure_is_not_reported_as_disabled(self):
        with patch.object(helper.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(RuntimeError, 'Unable to determine SSH service state'):
                helper.unit_active('ssh.service')

    def test_no_character_mix_rules(self):
        for password in (b'aaaaaa', b'1234567', b'password'):
            helper.validate_password(password)

    def test_prepare_preserves_initial_dev_access(self):
        self.action('prepare')
        self.assertFalse(helper.DISABLED.exists())
        self.assertFalse(helper.CONFIG.exists())
        self.assertFalse(helper.account_password_configured())

    def test_migration_requires_new_dev_password(self):
        helper.CONFIG.write_text('AllowUsers artemis-mod\n')
        (helper.ROOT / 'password.hash').write_bytes(helper.password_hash(PASSWORD.encode()))
        self.action('prepare')
        self.assertTrue(helper.DISABLED.exists())
        self.assertIn('AllowUsers dev', helper.CONFIG.read_text())
        self.assertFalse(helper.account_password_configured())
        self.assertFalse(self.authenticate(PASSWORD))
        self.action('enable', PASSWORD)
        self.action('prepare')
        self.assertFalse(helper.DISABLED.exists())
        self.assertTrue(self.authenticate(PASSWORD))

    def test_missing_hash_does_not_restore_original_password(self):
        self.action('disable')
        self.action('enable', PASSWORD)
        helper.credential_path().unlink()
        self.assertTrue(helper.account_password_configured())
        self.assertFalse(self.authenticate(PASSWORD))
        self.action('prepare')
        self.assertTrue(helper.DISABLED.exists())

    def test_configured_image_user_is_used(self):
        helper.ACCOUNT_FILE.write_text('lite\n')
        self.action('disable')
        self.action('enable', PASSWORD)
        self.assertIn('AllowUsers lite', helper.CONFIG.read_text())
        self.assertTrue(self.authenticate(PASSWORD, PAM_USER='lite'))
        self.assertFalse(self.authenticate(PASSWORD))

if __name__ == '__main__':
    unittest.main()
