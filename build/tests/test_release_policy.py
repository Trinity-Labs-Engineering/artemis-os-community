"""Profile enforcement, storage replay and legacy receiver migration."""
from contextlib import nullcontext
from pathlib import Path
import runpy
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

BUILD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BUILD / 'storage'))
import provision
import storage


class SignedProfiles(unittest.TestCase):
    def setUp(self):
        checker = BUILD / 'rootfs/usr/lib/rauc/artemis-profile-check'
        self.check = runpy.run_path(str(checker))['check']
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bundle = Path(tmp.name)
        self.record = self.bundle / 'artemis-profile'
        self.env = dict(RAUC_SYSTEM_COMPATIBLE='artemis-cm5', RAUC_MF_COMPATIBLE='artemis-cm5',
                        RAUC_BUNDLE_MOUNT_POINT=tmp.name)

    def invoke(self, signed):
        args = ['hook', 'install-check'] if signed else ['pre-install']
        with (patch.dict(os.environ, self.env, clear=True), patch.object(sys, 'argv', args),
              patch.dict(self.check.__globals__, __file__=str(self.bundle / 'hook'))):
            return self.check()

    def test_upgrades_do_not_require_installed_profile_or_release_notes(self):
        # A legacy slot may have neither file. Even on a marked slot the
        # installed profile must not constrain the signed target profile.
        for signed in (True, False):
            for target in ('standard\n', 'sd-production\n'):
                with self.subTest(signed=signed, target=target):
                    self.record.write_text(target)
                    with patch.object(Path, 'read_text', autospec=True, side_effect=Path.read_text) as read:
                        self.assertTrue(self.invoke(signed))
                        read.assert_called_once_with(self.record)

    def test_reject_invalid_or_missing_bundle_profile(self):
        for signed in (True, False):
            for invalid in ('unknown\n', '', 'standard\nsd-production\n'):
                self.record.write_text(invalid)
                self.assertFalse(self.invoke(signed))
            self.record.unlink()
            with self.assertRaises(FileNotFoundError):
                self.invoke(signed)

    def test_signed_hook_requires_matching_hardware(self):
        for target in ('standard\n', 'sd-production\n'):
            self.record.write_text(target)
            for system, candidate in (('artemis-cm5', 'another-board'), ('', ''), ('artemis-cm5', '')):
                self.env.update(RAUC_SYSTEM_COMPATIBLE=system, RAUC_MF_COMPATIBLE=candidate)
                self.assertFalse(self.invoke(True))


class Storage(unittest.TestCase):
    def test_journal_replay_precedes_partition_write(self):
        disk = Mock()
        node = Path('p7')
        policy = dict(uuid='uuid', root5='a', root6='b', original=1024)
        with (patch.object(storage, 'capacity', return_value=2048),
              patch.object(storage, 'plan', return_value=([(0, 2)]*7, 8192, ['write'])),
              patch.object(storage, 'verify_nodes', return_value={5:'a', 6:'b', 7:node}),
              patch.object(storage, 'filesystem', side_effect=lambda n: {'UUID':n}),
              patch.object(storage, 'idle'), patch.object(storage, 'check_data'),
              patch.object(storage, 'report_ext', return_value=(1024, 8, 9, 9)),
              patch.object(storage, 'tool_environment', return_value={'E2FSCK_TIME': '1797368500'}),
              patch.object(storage.subprocess, 'run', return_value=Mock(returncode=0)) as run,
              patch.object(storage, 'probe', return_value={'phase':'complete', 'policy':policy}),
              patch.object(os, 'open', side_effect=AssertionError('unexpected disk write'))):
            disk.open = Mock(return_value=nullcontext(Mock()))
            storage.grow(disk, node, policy)
            run.assert_called_once_with(['e2fsck', '-fp', node], env={'E2FSCK_TIME': '1797368500'})

    def test_repeat_opt_out_does_not_follow_links_or_remove_pairing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / 'artemis/btmidi/enabled'
            marker.parent.mkdir(parents=True)
            marker.write_text('1')
            private = root / 'pairings'
            private.write_text('keep')
            for _ in range(2):
                provision.retire_receiver(root)
                self.assertFalse(marker.exists())
            marker.parent.rmdir()
            marker.parent.symlink_to(root)
            (root / 'enabled').write_text('unrelated')
            provision.retire_receiver(root)
            self.assertEqual((root / 'enabled').read_text(), 'unrelated')
            self.assertEqual(private.read_text(), 'keep')
