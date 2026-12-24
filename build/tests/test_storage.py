"""Factory sizing, legacy skips and private USB transaction regression tests."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'storage'))
import provision as p
import storage as s


class ClockTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.stamp = Path(directory.name) / 'storage-epoch'
        self.enterContext(patch.object(s, 'POLICY', self.stamp.with_name('storage.json')))
        self.stamp.write_text('1797368500\n')

    def test_scoped_clock_and_valid_rtc(self):
        keys = ['E2FSCK_TIME', 'E2FSPROGS_FAKE_TIME', 'SOURCE_DATE_EPOCH']
        with patch.dict(os.environ, dict.fromkeys(keys, '8')):
            for now in (9, 1700000000, 1797368500, 1800000000):
                with self.subTest(now=now), patch.object(s.time, 'time', return_value=now):
                    env = s.tool_environment()
                    self.assertNotIn('SOURCE_DATE_EPOCH', env)
                    for key in keys[:2]:
                        self.assertEqual(env.get(key), '1797368500' if now < 1797368500 else None)
                    self.assertTrue(all(os.environ[k] == '8' for k in keys))

    def test_missing_or_corrupt_stamp(self):
        self.stamp.unlink()
        with self.assertRaises(FileNotFoundError):
            s.tool_environment()
        for bad in ('', '0000000009', '4294967296', '123456789a', '1797368500\n1'):
            self.stamp.write_text(bad)
            with self.assertRaises(ValueError):
                s.tool_environment()

    def test_tool_status_and_arguments(self):
        env = {'E2FSCK_TIME': '1797368500'}
        for name, args in [('resize2fs', ['resize2fs', 'node']), ('e2fsck', ['e2fsck', '-fp', 'node'])]:
            for rc in (0, 1, 2, 4, 8, -9):
                with (self.subTest(tool=name, rc=rc), patch.object(s, 'report_ext'),
                      patch.object(s.subprocess, 'run', return_value=Mock(returncode=rc)) as run):
                    if rc == 0 or (rc == 1 and name == 'e2fsck'):
                        s.run_tool(name, 'node', env)
                    else:
                        with self.assertRaises(ValueError):
                            s.run_tool(name, 'node', env)
                    run.assert_called_once_with(args, env=env)

    def test_stale_success_does_not_edit_partition(self):
        nodes = {n: Path(str(n)) for n in (5, 6, 7)}
        disk = self.stamp
        policy = dict(original=8, root5='a', root6='a', uuid='data')
        with (patch.object(s, 'capacity', return_value=12),
              patch.object(s, 'plan', return_value=([(0, 1)]*7, 12, [1])),
              patch.object(s, 'verify_nodes', return_value=nodes),
              patch.object(s, 'filesystem', return_value={'UUID': 'a'}),
              patch.object(s, 'check_data'), patch.object(s, 'idle'),
              patch.object(s, 'report_ext', return_value=(8, 40, 9, 30)),
              patch.object(s, 'probe', return_value={'policy': policy, 'phase': 'pending'}),
              patch.object(s, 'run_tool', return_value=(8, 40, 9, 30)) as run,
              patch.object(s, 'edit', side_effect=AssertionError)):
            with self.assertRaisesRegex(ValueError, 'predates last mount'):
                s.grow(disk, nodes[7], policy)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0], 'e2fsck')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.node = Path(directory.name) / 'p7'
        self.node.touch()
        self.proof = self.node.with_name('proof')
        self.policy = dict(original=8*s.MIB, uuid='factory')
        self.enterContext(patch.object(s, 'PROOF', self.proof))
        self.enterContext(patch.object(s, 'boot_disk', return_value=('disk', self.node)))
        self.enterContext(patch.object(s, 'read_json', return_value=self.policy))
        self.enterContext(patch.object(s, 'filesystem', return_value={'UUID': 'factory'}))
        self.enterContext(patch.object(s, 'capacity', return_value=32*2048+1))
        self.enterContext(patch.object(s, 'sysnum', side_effect=lambda _, key: self.geometry[key]))
        self.geometry = {'start': 20*2048, 'size': 12*2048}

    def test_sized_data_never_mounted_before_normal_fsck(self):
        with (patch.object(s, 'ext_size', return_value=12*s.MIB),
              patch.object(s, 'grow', side_effect=AssertionError),
              patch.object(s, 'probe', side_effect=AssertionError)):
            s.early()
            self.assertEqual(self.proof.read_text(), s.proof(self.node, self.policy, 12*s.MIB))
            self.proof.unlink()
            with patch.object(s, 'capacity', return_value=64*2048):
                s.early()
            self.assertFalse(self.proof.exists())

    def test_recover_before_first_probe_and_respect_recovered_state(self):
        # p7 length is durable but resize2fs has not run yet.
        events = []

        def check(name, node, env):
            events.append(name)
            return 8*s.MIB, 1, 1, 1

        def probe(node):
            events.append('probe')
            return state

        with (patch.object(s, 'ext_size', return_value=8*s.MIB),
              patch.object(s, 'factory_plan', return_value=(0, [(0, 12*2048)]*7, 12*s.MIB, [])),
              patch.object(s, 'report_ext', return_value=(8*s.MIB, 1, 1, 1)),
              patch.object(s, 'idle'), patch.object(s, 'check_data'), patch.object(s, 'tool_environment'),
              patch.object(s, 'run_tool', side_effect=check),
              patch.object(s, 'probe', side_effect=probe),
              patch.object(s, 'edit', side_effect=AssertionError)):
            for state in (None, {'phase': 'complete'}):
                events.clear()
                s.early()
                self.assertEqual(events, ['e2fsck', 'probe'])
                self.assertFalse(self.proof.exists())
            with patch.object(s, 'run_tool', side_effect=ValueError('check failed')):
                events.clear()
                with self.assertRaisesRegex(ValueError, 'check failed'):
                    s.early()
                self.assertEqual(events, [])

    def test_size_proof_alone_cannot_authorize_allocation(self):
        state = dict(phase='pending', policy=self.policy)
        with (patch.object(p, 'boot_disk', return_value=('disk', self.node)),
              patch.object(p, 'DATA', self.node.parent), patch.object(p, 'PROOF', self.proof),
              patch.object(Path, 'is_mount', return_value=True),
              patch.object(p, 'output', return_value='/'), patch.object(p, 'retire_receiver'),
              patch.object(p, 'read_state', return_value=state), patch.object(p, 'check_data'),
              patch.object(p, 'sysnum', return_value=12*2048),
              patch.object(p, 'ext_size', return_value=12*s.MIB),
              patch.object(p, 'factory_plan', return_value=(0, [], 12*s.MIB, [1])),
              patch.object(p, 'provision', side_effect=AssertionError),
              patch.object(Path, 'stat', return_value=Mock(st_dev=1, st_rdev=1))):
            self.proof.write_text(s.proof(self.node, self.policy, 12*s.MIB))
            with self.assertRaisesRegex(ValueError, 'incomplete factory growth'):
                p.run()

    def test_probe_allows_journal_replay(self):
        with (patch.object(Path, 'mkdir'), patch.object(Path, 'stat', return_value=Mock(st_dev=1, st_rdev=1)),
              patch.object(s, 'read_state'), patch.object(s.subprocess, 'run') as run):
            s.probe(self.node)
            mount, umount = run.call_args_list
            self.assertEqual(mount.args[0][4], 'ro,nosuid,nodev,noexec')
            self.assertEqual(umount.args[0][0], 'umount')


class PolicyTests(unittest.TestCase):
    def test_examples(self):
        for capacity, data, usb, protected in (
                (29 << 30, 8192, 4096, 4096),
                (32_000_000_000, 9013, 4711, 4302),
                (64_000_000_000, 39531, 27600, 11931),
                (128_000_000_000, 100566, 73376, 27190)):
            size = capacity // s.MIB * s.MIB - (21 << 30)
            self.assertEqual(size, data * s.MIB)
            request, target = s.allocation(8 << 30, 4 << 30, 75, size, size, 512 * s.MIB)
            self.assertEqual(request, target)
            self.assertEqual(target, usb * s.MIB)
            self.assertEqual(size - target, protected * s.MIB)

    def test_limits(self):
        m = s.MIB
        for percent in (0, 75, 100):
            request, target = s.allocation(8*m, 3*m, percent, 15*m-1, 6*m+50, m)
            self.assertEqual(request, (3 + 6*percent//100)*m)
            self.assertEqual(target, min(request, 5*m))
        self.assertEqual(s.allocation(8*m, 0, 100, 15*m, 0, m), (0, 0))
        self.assertEqual(s.allocation(8*m, 3*m, 100, 16*m, 4*m, m)[1], 3*m)
        self.assertLessEqual(s.allocation(m, m, 100, s.MAX, s.MAX, 0)[1], s.MAX)
        for args in [(8, 2, percent, 8, 8, 1) for percent in (-1, 101, 2.5, '5', True)] + [
                (8, 2, 0, 7, 8, 1), (8, 2, 75, 8, 2, 1), (8, 2, 0, 8, s.MAX+1, 1)]:
            with self.assertRaises(ValueError):
                s.allocation(*args)

    def test_legacy_both_phases(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            node = data / 'node'
            node.touch()
            with (patch.object(s, 'boot_disk', return_value=(None, node)),
                  patch.object(s, 'filesystem', return_value={'UUID': 'legacy'}),
                  patch.object(s, 'probe', side_effect=AssertionError),
                  patch.object(s, 'grow', side_effect=AssertionError),
                  patch.object(p, 'boot_disk', return_value=(None, node)),
                  patch.object(p, 'DATA', data),
                  patch.object(Path, 'is_mount', return_value=True),
                  patch.object(p, 'output', return_value='/'),
                  patch.object(p, 'provision', side_effect=AssertionError),
                  patch.object(s, 'read_json', return_value={'uuid': 'factory'})):
                with patch.object(Path, 'stat', return_value=Mock(st_dev=1, st_rdev=1)):
                    with patch.object(Path, 'lstat', side_effect=FileNotFoundError):
                        s.early()
                        p.run()
            self.assertEqual(list(data.iterdir()), [node])

    def test_stale_geometry(self):
        with (patch.object(s, 'partitions', return_value={n: Path(str(n)) for n in range(1, 8)}),
              patch.object(Path, 'is_block_device', return_value=True),
              patch.object(Path, 'stat', return_value=Mock(st_rdev=0)),
              patch.object(Path, 'read_text', return_value='0:0'),
              patch.object(s, 'sysnum', side_effect=lambda n, field: 1 if n.name == '7' and field == 'size' else 2)):
            with self.assertRaisesRegex(ValueError, 'stale kernel'):
                s.verify_nodes(None, [(2, 2)] * 7)


@unittest.skipUnless(os.geteuid() == 0, 'root required for protected staging')
class UsbTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = Path(directory.name)
        usb = data / 'artemis/usb'
        usb.mkdir(mode=0o700, parents=True)
        usb.parent.chmod(0o1775)
        local = data / 'artemis/user-files'
        local.mkdir(mode=0o755)
        (data / s.STATE).mkdir(mode=0o700)
        for name, value in dict(DATA=data, USB=usb, LOCAL=local, FINAL=usb/'transfer.img',
                                STAGE=usb/'.factory.tmp', GADGETS=data/'gadgets').items():
            self.enterContext(patch.object(p, name, value))
        self.state = dict(policy=dict(version=1, base=32*s.MIB, percent=75, reserve=s.MIB,
                                      original=64*s.MIB, uuid='fixture', root5='a', root6='b', layout=[0]*4),
                          phase='pending', target=0, inode=0, serial='', reason='')
        self.size = 80*s.MIB

    def test_interrupt_and_resume(self):
        with patch.object(p, 'initialize_directories', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                p.provision(self.state, self.size)
        self.assertEqual(self.state['phase'], 'allocating')
        with patch.object(p, 'publish', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                p.provision(self.state, self.size)
        self.assertEqual(self.state['phase'], 'verified')
        os.link(p.STAGE, p.FINAL)
        before = p.FINAL.stat()
        with patch.object(p, 'stage', side_effect=AssertionError):
            p.provision(self.state, self.size)
            self.assertEqual(s.read_state(p.DATA)['phase'], 'complete')
            p.provision(self.state, self.size)
            self.assertEqual(p.FINAL.stat().st_ino, before.st_ino)
            self.assertEqual(p.FINAL.stat().st_size, 44*s.MIB)
            with p.FINAL.open('r+b') as f:
                f.write(b'0'*512)
            with self.assertRaises(ValueError):
                p.provision(self.state, self.size)
            p.FINAL.unlink()
            with self.assertRaises(FileNotFoundError):
                p.provision(self.state, self.size)

    def test_conflicts(self):
        p.FINAL.symlink_to('/dev/null')
        with self.assertRaises(ValueError):
            p.provision(self.state, self.size)
        p.FINAL.unlink()
        for path in (p.STAGE, p.FINAL, p.USB/'other'):
            path.touch(mode=0o600)
            with self.assertRaises(ValueError):
                p.provision(self.state, self.size)
            self.assertTrue(path.exists())
            path.unlink()
        with patch.object(p, 'available', return_value=0):
            with self.assertRaises(ValueError):
                p.provision(self.state, self.size)
        (p.GADGETS/'active').mkdir(parents=True)
        (p.GADGETS/'active/UDC').write_text('controller')
        with self.assertRaises(ValueError):
            p.provision(self.state, self.size)
        self.assertEqual(self.state['phase'], 'pending')

    def test_disabled(self):
        self.state['policy']['base'] = 0
        with patch.object(p, 'stage', side_effect=AssertionError):
            p.provision(self.state, self.size)
            self.assertEqual(self.state['phase'], 'complete')
            self.assertFalse(p.FINAL.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
