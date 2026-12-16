#!/usr/bin/env python3
"""Offline QC orchestration, recovery, archive, and strict certificate regressions."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


QC = load('qc_runner_tests', ROOT / 'scripts/qc_testing/qc_runner.py')
DEVICE = load('qc_device_tests', ROOT / 'scripts/qc_testing/device_qc.py')


def xrun_log():
    records = [{'type': 'start'}]
    for count in (10, 20):
        for name in ('VL1', 'VL2'):
            records.append({'type': 'sample', 'instance': name,
                            'diagnostics': {'available': True, 'callbackCount': count}})
    records.append({'type': 'summary', 'reason': 'SIGTERM', 'instances': {
        name: {'successfulSamples': 2, 'observedXruns': 0, 'unavailableSamples': 0, 'counterResets': 0}
        for name in ('VL1', 'VL2')}})
    return records


class EvidenceTests(unittest.TestCase):
    def test_xrun_gate_rejects_xruns_outages_resets_missing_or_stalled_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'xruns.jsonl'
            for key in (None, 'observedXruns', 'unavailableSamples', 'counterResets', 'successfulSamples', 'stalled'):
                records = xrun_log()
                if key == 'stalled':
                    records[3]['diagnostics']['callbackCount'] = 10
                elif key:
                    records[-1]['instances']['VL1'][key] = 1
                path.write_text('\n'.join(json.dumps(row) for row in records))
                passed, _, _ = QC.evaluate_xruns(path)
                self.assertEqual(passed, key is None, key)
            for records in ([], xrun_log()[:-1], [xrun_log()[-1]]):
                path.write_text('\n'.join(json.dumps(row) for row in records))
                with self.assertRaises(ValueError):
                    QC.evaluate_xruns(path)

    def test_zero_exit_needs_complete_qualified_switching_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = root / 'preset_switching_fixture/results.json'
            result.parent.mkdir()
            good = {'execution_status': 'completed', 'completed_transition_count': 2100,
                    'planned_transition_count': 2100, 'release_evaluation': {'passed': True}}
            result.write_text(json.dumps(good))
            self.assertIn('2,000', QC.verify_switching(root))
            for changes in ({'completed_transition_count': 2000}, {'execution_status': 'interrupted'},
                            {'release_evaluation': {'passed': False}}, {'failure': 'bad signal'}):
                result.write_text(json.dumps({**good, **changes}))
                with self.assertRaises(ValueError):
                    QC.verify_switching(root)

    def test_certificate_needs_every_stage_including_restoration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'qc-run'
            root.mkdir()
            stages = {name: {'status': 'PASS', 'detail': ''} for name in QC.STAGES}
            self.assertTrue(QC.report(root, {}, stages))
            stages['Restoration']['status'] = 'FAIL'
            self.assertFalse(QC.report(root, {}, stages))
            self.assertIn('DO NOT SHIP', (root.parent / 'QC.md').read_text())

    def test_host_suffix_and_hostile_host_validation(self):
        self.assertEqual(QC.target_host('216', '192.168.1', 'dev'), 'dev@192.168.1.216')
        self.assertEqual(QC.target_host('test@artemis.local', '', 'dev'), 'test@artemis.local')
        for value in ('999', '0', '-oProxyCommand=bad', 'host; touch /tmp/no', '$(bad)'):
            with self.assertRaises(ValueError):
                QC.target_host(value, '192.168.1', 'dev')


class ArchiveTests(unittest.TestCase):
    def test_exact_TEST_label_not_similar_names(self):
        for name in ('artemis-houston-TEST.zip', 'artemis-houston-TEST-261104-0300.zip',
                     'artemis-houston-TEST-261104-0300-1.zip'):
            self.assertEqual(DEVICE.test_archive([{'name': name}]), name)
        self.assertIsNone(DEVICE.test_archive([{'name': 'artemis-houston-TESTING.zip'},
                                               {'name': 'artemis-houston-PRE-TEST-261104-0300.zip'}]))

    def test_import_only_assets_and_reject_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.zip'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('houston/data/NAM/Amps/a.nam', b'amp')
                archive.writestr('houston/data/IR/cab.wav', b'ir')
                archive.writestr('houston/data/objects/personal.json', b'private')
            self.assertEqual(DEVICE.extract_assets(source, root / 'out'), 2)
            self.assertEqual((root / 'out/NAM/Amps/a.nam').read_bytes(), b'amp')
            self.assertFalse((root / 'out/objects').exists())
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('houston/data/NAM/../../../escape.nam', b'bad')
            with self.assertRaises(ValueError):
                DEVICE.extract_assets(source, root / 'out')
            self.assertFalse((root / 'escape.nam').exists())

    def test_empty_pedal_can_use_the_archived_mixer_template(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'bank.zip'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('houston/data/presets/test/preset.json', '{"name":"Bench"}')
                archive.writestr('houston/data/presets/test/mixer.json', '{"data":[[100,100],34]}')
                archive.writestr('houston/data/objects/private.json', '{}')
            target = DEVICE.archive_template(source, root / 'template')
            self.assertEqual(json.loads((target / 'preset.json').read_text())['name'], 'Bench')
            self.assertTrue((target / 'mixer.json').exists())
            self.assertEqual(len(list(target.iterdir())), 2)

    def test_generate_fixture_from_fresh_library_and_backup_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'data'
            for category, count, ext in (('NAM/Pedals', 6, 'nam'), ('NAM/Amps', 12, 'nam'), ('IR', 6, 'wav')):
                folder = root / category
                folder.mkdir(parents=True)
                for index in range(count):
                    (folder / f'{index}.{ext}').write_text(f'{category}-{index}')
            template = root / 'presets/test'
            template.mkdir(parents=True)
            (template / 'preset.json').write_text('{"type":"Preset"}')
            (template / 'mixer.json').write_text(json.dumps({'type': 'Mixer', 'data': [[100] * 6, 34]}))
            args = DEVICE.argparse.Namespace(data_root=str(root), source='', template='',
                                            run_id='fixture', midi_channel=1)
            calls = []
            def api(path, body=None):
                calls.append((path, body))
                if path == '/api/storage/archives':
                    return {'archives': []}
                if body['name'].startswith('PRE-QC'):
                    self.assertTrue((template / 'preset.json').exists())
                    self.assertFalse((root / 'setlists/worst-case.json').exists())
                else:
                    self.assertTrue((root / 'setlists/worst-case.json').exists())
                    midi = json.loads((root / 'objects/midi-in-state.json').read_text())
                    self.assertEqual(midi['payload']['mode'], 'thru')
                return {'archive': {'name': 'artemis-houston-' + body['name'] + '.zip'}}
            # Use symlinks so shipped generator imports behave exactly as on the device.
            for name in ('populate.py', 'populate_worst_case.py'):
                (Path(directory) / name).symlink_to(ROOT / 'scripts/preset_switching_test' / name)
            with mock.patch.object(DEVICE, '__file__', str(Path(directory) / 'device_qc.py')), \
                 mock.patch.object(DEVICE, 'api', side_effect=api), \
                 mock.patch.object(DEVICE, 'stop_houston'), mock.patch.object(DEVICE, 'start_houston'):
                state = DEVICE.prepare(args, ROOT / 'src/houston', Path(directory) / 'state.json')
            self.assertTrue(state['fixture_ready'])
            self.assertEqual(calls[0][1]['name'], 'PRE-QC-fixture')
            self.assertEqual(len(list((root / 'presets').glob('*/preset.json'))), 653)
            for index in range(1, 7):
                firmware = json.loads((root / f'presets/worst-case-{index}/fw/firmware.json').read_text())
                self.assertFalse(firmware['v1_bypass'])
                self.assertFalse(firmware['v2_bypass'])
                self.assertTrue(all(firmware['loop_bypass'].values()))
                self.assertEqual(firmware['virtual_route'], {'v1': 1, 'v2': 4})
            self.assertFalse((root / 'presets/test').exists())

    def test_existing_TEST_restores_without_population(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = DEVICE.argparse.Namespace(data_root=str(root), source='missing.zip', template='',
                                            run_id='fixture', midi_channel=1)
            def api(path, body=None):
                if path == '/api/storage/archives':
                    return {'archives': [{'name': 'artemis-houston-TEST.zip'}]}
                return {'archive': {'name': 'backup.zip'}}
            with mock.patch.object(DEVICE, 'api', side_effect=api) as calls, \
                 mock.patch.object(DEVICE, 'stop_houston'), mock.patch.object(DEVICE, 'start_houston'), \
                 mock.patch.object(DEVICE, 'load_module') as load_module:
                state = DEVICE.prepare(args, ROOT / 'src/houston', root / 'state.json')
            load_module.assert_not_called()
            self.assertTrue(state['fixture_ready'])
            self.assertIn(mock.call('/api/storage/restore', {'archive': 'artemis-houston-TEST.zip'}), calls.call_args_list)


class OrchestrationTests(unittest.TestCase):
    def exercise(self, failure=None):
        with tempfile.TemporaryDirectory() as directory:
            run_commands = []
            session = mock.Mock()
            session.control = '/tmp/fixture-control'
            session.command.side_effect = lambda *args: ['ssh-fixture', *args]
            def remote_run(*args, **kwargs):
                if 'inspect' in args:
                    return json.dumps({'houston': str(ROOT / 'src/houston'), 'test_archive': 'TEST.zip'})
                if 'state' in args:
                    return json.dumps({'backup': 'PRE-QC.zip', 'test_archive': 'TEST.zip'})
                if args[0] == 'cat':
                    return '\n'.join(json.dumps(row) for row in xrun_log())
                if args[0] == 'python3' and 'print(p.read_text()' in args[-1]:
                    return '\n'.join(json.dumps(row) for row in xrun_log()[:-1])
                return ''
            session.run.side_effect = remote_run
            def logged(command, log, env):
                run_commands.append(command)
                if failure == 'prepare' and 'prepare' in command:
                    return 2
                if failure == 'restore' and 'restore' in command:
                    return 2
                if 'run_test.py' in ' '.join(command) and 'run' in command:
                    if failure == 'interrupt':
                        raise KeyboardInterrupt
                    folder = Path(command[command.index('--results-dir') + 1]) / 'preset_switching_mock'
                    folder.mkdir()
                    (folder / 'results.json').write_text(json.dumps({'execution_status': 'completed',
                        'planned_transition_count': 2100, 'completed_transition_count': 2100,
                        'release_evaluation': {'passed': True}}))
                    return 1 if failure == 'switching' else 0
                if 'relay_test.py' in ' '.join(command) and 'run' in command:
                    folder = Path(command[command.index('--results-dir') + 1]) / 'relay_switching_mock'
                    folder.mkdir()
                    (folder / 'evaluation.json').write_text('{"passed":true,"passed_presets":647}')
                return 0
            watcher = mock.Mock()
            watcher.poll.return_value = None
            def local_run(command, **kwargs):
                ports = [f'system:capture_{i}' for i in range(2, 9)] + [f'system:playback_{i}' for i in range(1, 7)]
                return subprocess.CompletedProcess(command, 0, stdout='\n'.join(ports) if command == ['jack_lsp'] else 'fixture')
            with mock.patch.object(QC, 'Session', return_value=session), \
                 mock.patch.object(QC, 'run_logged', side_effect=logged), \
                 mock.patch.object(QC.shutil, 'which', return_value='/bin/mock'), \
                 mock.patch.object(QC.subprocess, 'run', side_effect=local_run), \
                 mock.patch.object(QC.subprocess, 'Popen', return_value=watcher), \
                 mock.patch.object(QC, 'source_archive', return_value=None), \
                 mock.patch('builtins.input', return_value=''):
                rc = QC.main(['--host', '216', '--cert-dir', directory])
            artifact = next(Path(directory).glob('qc-*/QC.json'))
            result = json.loads(artifact.read_text())
            self.assertEqual(sum('prepare' in cmd for cmd in run_commands), 1)
            self.assertEqual(sum('restore' in cmd for cmd in run_commands), 1)
            self.assertEqual(result['stages']['Restoration']['status'], 'FAIL' if failure == 'restore' else 'PASS')
            session.close.assert_called_once()
            return rc, run_commands, result

    def test_single_switching_pass_then_one_relay_pass(self):
        rc, commands, result = self.exercise()
        self.assertEqual(rc, 0)
        self.assertTrue(result['passed'])
        hardware = [cmd for cmd in commands if 'run' in cmd and 'ssh-fixture' not in cmd]
        self.assertEqual(len(hardware), 2)
        self.assertIn('run_test.py', hardware[0][1])
        self.assertIn('--repeats', hardware[0])
        self.assertEqual(hardware[0][hardware[0].index('--repeats') + 1], '100')
        self.assertIn('relay_test.py', hardware[1][1])

    def test_completed_switch_failure_still_runs_relays_and_restores(self):
        rc, commands, result = self.exercise('switching')
        self.assertEqual(rc, 1)
        self.assertEqual(result['stages']['Relay coverage']['status'], 'PASS')
        self.assertFalse(result['passed'])

    def test_prepare_failure_restores_and_skips_measurements(self):
        rc, commands, result = self.exercise('prepare')
        self.assertEqual(rc, 1)
        self.assertEqual(result['stages']['Switching qualification']['status'], 'NOT RUN')

    def test_interrupt_preserves_failure_certificate_and_restores(self):
        rc, commands, result = self.exercise('interrupt')
        self.assertEqual(rc, 130)
        self.assertFalse(result['passed'])
        self.assertEqual(result['stages']['Relay coverage']['status'], 'NOT RUN')

    def test_restore_failure_prevents_certification_after_passing_measurements(self):
        rc, commands, result = self.exercise('restore')
        self.assertEqual(rc, 1)
        self.assertFalse(result['passed'])
        self.assertEqual(result['stages']['Switching qualification']['status'], 'PASS')
        self.assertEqual(result['stages']['Device XRUNs']['status'], 'PASS')

    def test_missing_bench_tools_writes_failure_without_contacting_pedal(self):
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(QC.shutil, 'which', return_value=None), \
             mock.patch.object(QC, 'Session') as session:
            self.assertEqual(QC.main(['--cert-dir', directory]), 1)
            session.assert_not_called()
            self.assertIn('DO NOT SHIP', (Path(directory) / 'QC.md').read_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
