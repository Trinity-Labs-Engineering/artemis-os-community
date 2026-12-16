"""Exercise the generated PAM stack without changing the host's PAM or accounts."""
import ctypes as C
import ctypes.util
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
PAM_LIBRARY = ctypes.util.find_library('pam')


@unittest.skipUnless(PAM_LIBRARY, 'requires Linux PAM')
class AccountPamTest(unittest.TestCase):
    def test_initial_fallback_replacement_sudo_and_missing_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pam = root / 'etc/pam.d'
            pam.mkdir(parents=True)
            # If our managed password ever falls back, pam_permit will expose it.
            (pam / 'common-auth').write_text('auth required pam_permit.so\n')
            legacy = ('# Artemis SSH password authentication\n'
                      'auth [success=1 default=ignore] pam_succeed_if.so user != artemis-mod\n'
                      'auth [success=done default=die] pam_exec.so quiet expose_authtok /usr/local/sbin/artemis-ssh-access authenticate\n')
            (pam / 'sshd').write_text(legacy + '@include common-auth\n')
            (pam / 'sudo').write_text('@include common-auth\n')
            (pam / 'su').write_text('@include common-auth\n')
            bindir = root / 'test-bin'
            bindir.mkdir()
            (bindir / 'id').write_text('#!/bin/sh\necho 0\n')
            (bindir / 'id').chmod(0o755)
            chroot = bindir / 'chroot-test'
            chroot.write_text('#!/bin/sh\nexit 0\n')
            chroot.chmod(0o755)
            env = {**os.environ, 'PATH': str(bindir) + ':' + os.environ['PATH'],
                   'ARTEMIS_CHROOT_EXEC': str(chroot), 'ARTEMIS_IMAGE_USER': 'dev',
                   'ARTEMIS_REPO_ROOT': str(REPO)}
            for _ in range(2):  # Image configuration must be repeatable.
                policy_file = root / 'etc/sudoers.d/021-artemis-ssh-access'
                if policy_file.exists():  # This fixture runs without real root.
                    policy_file.chmod(0o640)
                subprocess.run([str(REPO / 'build/scripts/configure_ssh_access.sh'), str(root)], env=env, check=True)
            self.assertNotIn('artemis-mod', (pam / 'sshd').read_text())
            self.assertEqual((pam / 'common-auth').read_text().count('@include artemis-account-auth'), 1)
            self.assertEqual((root / 'etc/artemis/ssh-account').read_text(), 'dev\n')
            self.assertIn('After=artemis-ssh-access-prepare.service', (root / 'etc/systemd/system/ssh.service.d/artemis-access.conf').read_text())
            helper_path = root / 'usr/local/sbin/artemis-ssh-access'
            source = helper_path.read_text().replace("pathlib.Path('/data/system/ssh-access')", f'pathlib.Path({str(root / "state")!r})').replace("pathlib.Path('/etc/artemis/ssh-account')", f'pathlib.Path({str(root / "etc/artemis/ssh-account")!r})')
            helper_path.write_text(source)
            auth = pam / 'artemis-account-auth'
            auth.write_text(auth.read_text().replace('/usr/local/sbin/artemis-ssh-access', str(helper_path)))
            # PAM resolves @include against the host configuration even with
            # pam_start_confdir. Inline the generated includes for isolation.
            common = (pam / 'common-auth').read_text().replace('@include artemis-account-auth\n', auth.read_text())
            for service in ('sshd', 'sudo', 'su'):
                config = pam / service
                config.write_text(config.read_text().replace('@include common-auth\n', common))
            loader = importlib.machinery.SourceFileLoader('pam_test_helper', str(helper_path))
            helper = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(helper)
            helper.ROOT.mkdir()

            lib = C.CDLL(PAM_LIBRARY)
            libc = C.CDLL(None)
            libc.calloc.argtypes = [C.c_size_t, C.c_size_t]
            libc.calloc.restype = C.c_void_p
            libc.strdup.argtypes = [C.c_char_p]
            libc.strdup.restype = C.c_void_p
            class Message(C.Structure):
                _fields_ = [('style', C.c_int), ('message', C.c_char_p)]
            class Response(C.Structure):
                _fields_ = [('response', C.c_void_p), ('code', C.c_int)]
            callback = C.CFUNCTYPE(C.c_int, C.c_int, C.POINTER(C.POINTER(Message)), C.POINTER(C.POINTER(Response)), C.c_void_p)
            password = b''
            @callback
            def conversation(count, messages, output, data):
                responses = C.cast(libc.calloc(count, C.sizeof(Response)), C.POINTER(Response))
                for i in range(count):
                    if messages[i].contents.style in (1, 2):
                        responses[i].response = libc.strdup(password)
                output[0] = responses
                return 0
            class Conversation(C.Structure):
                _fields_ = [('callback', callback), ('data', C.c_void_p)]
            conv = Conversation(conversation, None)
            lib.pam_start_confdir.argtypes = [C.c_char_p, C.c_char_p, C.POINTER(Conversation), C.c_char_p, C.POINTER(C.c_void_p)]
            lib.pam_authenticate.argtypes = [C.c_void_p, C.c_int]
            lib.pam_end.argtypes = [C.c_void_p, C.c_int]
            def authenticate(service, user, candidate):
                nonlocal password
                password = candidate
                handle = C.c_void_p()
                result = lib.pam_start_confdir(service, user, C.byref(conv), str(pam).encode(), C.byref(handle))
                self.assertEqual(result, 0)
                try:
                    return lib.pam_authenticate(handle, 0)
                finally:
                    lib.pam_end(handle, 0)

            self.assertEqual(authenticate(b'sshd', b'dev', b'original'), 0)
            # Merely turning SSH off must not change the local dev password.
            helper.DISABLED.touch()
            self.assertEqual(authenticate(b'sudo', b'dev', b'original'), 0)
            helper.credential_path().with_suffix('.configured').touch()
            helper.credential_path().write_bytes(helper.password_hash(b'devpass1'))
            for service in (b'sshd', b'sudo', b'su'):
                self.assertEqual(authenticate(service, b'dev', b'devpass1'), 0)
                self.assertNotEqual(authenticate(service, b'dev', b'wrong-password'), 0)
                self.assertEqual(authenticate(service, b'root', b'untouched'), 0)
            helper.credential_path().write_bytes(helper.password_hash(b'another password'))
            for service in (b'sshd', b'sudo', b'su'):
                self.assertEqual(authenticate(service, b'dev', b'another password'), 0)
                self.assertNotEqual(authenticate(service, b'dev', b'devpass1'), 0)
            helper.credential_path().unlink()
            self.assertNotEqual(authenticate(b'sudo', b'dev', b'original'), 0)


if __name__ == '__main__':
    unittest.main()
