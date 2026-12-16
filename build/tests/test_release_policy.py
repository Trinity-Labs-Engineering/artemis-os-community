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
    def test_signed_and_local_checks(self):
        checker = runpy.run_path(str(BUILD / 'rootfs/usr/lib/rauc/artemis-profile-check'))['check']
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            record = directory / 'artemis-profile'
            environment = dict(RAUC_SYSTEM_COMPATIBLE='artemis-cm5', RAUC_MF_COMPATIBLE='artemis-cm5',
                               RAUC_BUNDLE_MOUNT_POINT=root)
            for args in (['pre-install'], ['hook', 'install-check']):
                for active in ('standard\n', 'sd-production\n', 'unknown\n'):
                    with (patch.dict(os.environ, environment), patch.object(sys, 'argv', args),
                          patch.dict(checker.__globals__, running=lambda: active, __file__=str(directory / 'hook'))):
                        for incoming in ('standard\n', 'sd-production\n', 'unknown\n', ''):
                            record.write_text(incoming)
                            self.assertEqual(checker(), incoming == active and active != 'unknown\n')
                        record.unlink()
                        with self.assertRaises(FileNotFoundError):
                            checker()
                        if len(args) > 1:
                            os.environ['RAUC_MF_COMPATIBLE'] = 'another-board'
                            self.assertFalse(checker())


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
