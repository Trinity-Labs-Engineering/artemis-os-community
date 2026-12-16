from pathlib import Path
from tempfile import TemporaryDirectory
import runpy
import unittest
from unittest.mock import patch


class HostIdentityTest(unittest.TestCase):
    def test_clones_reboot_migration_and_interruption(self):
        module = runpy.run_path(str(Path(__file__).parents[1] / "rootfs/usr/local/sbin/artemis-ssh-identity"))
        prepare = module["prepare"]
        with TemporaryDirectory() as a, TemporaryDirectory() as b:
            with self.assertRaises(RuntimeError):
                prepare(Path(a))
            with patch.object(Path, "is_mount", return_value=True):
                prepare(Path(a))
                prepare(Path(b))
                def identities(root):
                    keys = sorted((Path(root) / "system/ssh").glob("*_key"))
                    self.assertEqual(len(keys), 3)
                    for key in keys:
                        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
                        self.assertEqual(key.with_suffix(".pub").stat().st_mode & 0o777, 0o644)
                    return [module["fingerprint"](module["derive"](key)) for key in keys]
                one = identities(a)
                self.assertTrue(set(one).isdisjoint(identities(b)))
                pub = Path(a) / "system/ssh/ssh_host_ed25519_key.pub"
                pub.unlink()
                prepare(Path(a))
                self.assertEqual(one, identities(a))
                module["SHARED"].add(one[0])
                prepare(Path(a))
                after = identities(a)
                self.assertNotEqual(one[0], after[0])
                self.assertEqual(one[1:], after[1:])
                pub.unlink()
                pub.symlink_to(Path(b))
                with self.assertRaises(RuntimeError):
                    prepare(Path(a))
