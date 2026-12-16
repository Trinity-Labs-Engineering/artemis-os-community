#!/usr/bin/env python3
"""Per-pedal XR18 QC: backup, canonical fixture, stress, relay, restore, certify."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / 'scripts/preset_switching_test'
STAGES = ('Preparation', 'Relay control', 'Switching qualification', 'Relay coverage', 'Device XRUNs', 'Restoration')


def now():
    return datetime.now(timezone.utc).isoformat()


def target_host(value, prefix, user):
    value = value.strip()
    if value.isdigit():
        if not 1 <= int(value) <= 254:
            raise ValueError('IP suffix must be between 1 and 254.')
        value = prefix.rstrip('.') + '.' + str(int(value))
    if not re.fullmatch(r'(?:[a-zA-Z0-9_.-]+@)?[a-zA-Z0-9][a-zA-Z0-9_.:-]*', value):
        raise ValueError('Enter a hostname, IP address, or final IP octet.')
    return value if '@' in value else user + '@' + value


def source_archive(explicit):
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f'Source archive does not exist: {path}')
        return path
    candidates = sorted({*ROOT.glob('*.zip'), *(ROOT / 'artifacts').rglob('*.zip'),
                         *(ROOT / 'scripts/qc_testing').glob('*.zip')})
    if len(candidates) > 1:
        raise ValueError('Multiple source archives found; select one with --source-archive.')
    return candidates[0] if candidates else None


def evaluate_xruns(path):
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not records or records[0].get('type') != 'start' or records[-1].get('type') != 'summary':
        raise ValueError('XRUN log is missing its start or final summary.')
    summary = records[-1]
    if summary.get('reason') != 'SIGTERM':
        raise ValueError(f'XRUN monitor ended unexpectedly: {summary.get("reason")}')
    instances = summary.get('instances', {})
    if set(instances) != {'VL1', 'VL2'}:
        raise ValueError('Both production Guitarix instances must be monitored.')
    errors = []
    for name, row in instances.items():
        if row.get('successfulSamples', 0) < 2:
            errors.append(f'{name}: insufficient samples')
        for key in ('observedXruns', 'unavailableSamples', 'counterResets'):
            if row.get(key, -1) != 0:
                errors.append(f'{name}: {key}={row.get(key)}')
        samples = [r for r in records if r.get('type') == 'sample' and r.get('instance') == name]
        callbacks = [r.get('diagnostics', {}).get('callbackCount', 0) for r in samples]
        if len(callbacks) < 2 or callbacks[-1] <= callbacks[0]:
            errors.append(f'{name}: audio callbacks did not advance')
    return not errors, '; '.join(errors) or 'VL1/VL2: zero XRUNs, resets, or missing samples; callbacks advanced', summary


def verify_switching(folder):
    files = list(folder.glob('preset_switching_*/results.json'))
    if len(files) != 1:
        raise ValueError('Missing or ambiguous switching result artifact.')
    document = json.loads(files[0].read_text())
    if document.get('execution_status') != 'completed' or document.get('failure'):
        raise ValueError('Switching run did not complete.')
    if document.get('completed_transition_count') != 2100 or document.get('planned_transition_count') != 2100:
        raise ValueError('Expected 2,000 preset switches plus 100 next-song transitions.')
    if not document.get('release_evaluation', {}).get('passed'):
        raise ValueError('Switching release timing/behavior/coverage gates failed.')
    return '2,000 preset switches + 100 song transitions; release gates passed'


class Session:
    def __init__(self, target, control):
        self.target = target
        self.control = control
        self.options = ['-o', 'ControlMaster=auto', '-o', 'ControlPersist=7200',
                        '-o', f'ControlPath={control}', '-o', 'ConnectTimeout=15',
                        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3']

    def connect(self):
        # OpenSSH prompts securely on the terminal; no password in logs, env, or argv.
        subprocess.run(['ssh', *self.options, '-M', '-N', '-f', self.target], check=True)

    def command(self, *args):
        return ['ssh', *self.options, '-o', 'BatchMode=yes', self.target, shlex.join(map(str, args))]

    def run(self, *args, timeout=900):
        result = subprocess.run(self.command(*args), capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError(f'Device command failed ({result.returncode}): {result.stderr[-6000:]}')
        return result.stdout

    def upload(self, source, destination):
        with source.open('rb') as stream:
            subprocess.run(['ssh', *self.options, '-o', 'BatchMode=yes', self.target,
                            'cat > ' + shlex.quote(destination)], stdin=stream, check=True, timeout=1800)

    def close(self):
        subprocess.run(['ssh', *self.options, '-O', 'exit', self.target],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_logged(command, log, env):
    with log.open('w') as stream:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            for line in process.stdout:
                print(line, end='', flush=True)
                stream.write(line)
                stream.flush()
            return process.wait()
        except BaseException:
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            raise
        finally:
            process.stdout.close()


def report(directory, metadata, stages):
    passed = all(stages[name]['status'] == 'PASS' for name in STAGES)
    lines = ['# Artemis Device QC Certification', '',
             '> **PASS — device QC passed.**' if passed else '> **DO NOT SHIP — device QC failed or is incomplete.**', '',
             '| Field | Value |', '|---|---|']
    for key, value in metadata.items():
        lines.append(f'| {key} | {str(value).replace(chr(10), " ").replace("|", "/")} |')
    lines += ['', '| Stage | Result | Evidence |', '|---|---|---|']
    for name, result in stages.items():
        detail = result.get('detail', '').replace('\n', ' ').replace('|', '/')
        lines.append(f'| {name} | **{result["status"]}** | {detail} |')
    lines += ['', 'Raw logs, JSON results, audio, device state, and XRUN samples are stored alongside this certificate.',
              'The PRE-QC archive is retained on the device transfer drive for manual recovery.', '']
    text = '\n'.join(lines)
    (directory / 'QC.md').write_text(text)
    (directory / 'QC.json').write_text(json.dumps({'metadata': metadata, 'stages': stages, 'passed': passed}, indent=2) + '\n')
    latest = directory.parent / 'QC.md'
    latest.write_text(text.replace('alongside this certificate', f'in [{directory.name}]({directory.name}/QC.md)'))
    return passed


def parser():
    p = argparse.ArgumentParser(prog='./main.sh test qc', description=__doc__)
    p.add_argument('--host', default=os.getenv('ARTEMIS_HOST', ''), help='IP, hostname, user@host, or last octet (prompted if omitted)')
    p.add_argument('--ip-prefix', default='192.168.1')
    p.add_argument('--user', default='dev')
    p.add_argument('--serial', default='', help='Pedal serial/asset number recorded in the certificate')
    p.add_argument('--source-archive', help='Local Houston ZIP supplying NAM/Pedals, NAM/Amps, and IR assets')
    p.add_argument('--template', default='', help='Device preset bundle with calibrated mixer levels')
    p.add_argument('--houston-dir', default='', help='Installed Houston directory on the device (normally detected)')
    p.add_argument('--cert-dir', type=Path, default=ROOT / 'CERTS')
    p.add_argument('--python', default=sys.executable, help='Host Python with requirements.txt installed')
    p.add_argument('--midi-port', default=os.getenv('MIDI_PORT', 'X18/XR18'))
    p.add_argument('--audio-device', default=os.getenv('AUDIO_DEVICE', 'X18/XR18 Multichannel'))
    p.add_argument('--midi-channel', type=int, choices=range(1, 17), default=1)
    p.add_argument('--list', '-L', action='store_true', help='Describe stages without contacting hardware')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.list:
        print('\n'.join(STAGES))
        print('One stress pass: 100 traversals = 2,000 preset switches + 100 song transitions.')
        return 0
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6]
    directory = args.cert_dir.resolve() / ('qc-' + run_id)
    directory.mkdir(parents=True)
    stages = {name: {'status': 'NOT RUN', 'detail': ''} for name in STAGES}
    metadata = {'Started (UTC)': now(), 'Pedal': args.serial or 'not supplied', 'Host': args.host,
                'Run ID': run_id, 'Fixture': 'WORST_CASE + 647 physical relay states'}
    remote = None
    attempted_prepare = False
    watcher = None
    watcher_stream = None
    interrupted = False
    remote_dir = '/tmp/artemis-qc-' + run_id
    helper = remote_dir + '/device_qc.py'
    monitor_log = remote_dir + '/xruns.jsonl'
    monitor_pid = remote_dir + '/xrun.pid'
    common = ['--run-id', run_id, '--houston-dir', args.houston_dir,
              '--template', args.template, '--midi-channel', str(args.midi_channel)]
    env = dict(os.environ)

    def stage(name, command, validator=None):
        print(f'\nQC: {name}', flush=True)
        stages[name] = {'status': 'FAIL', 'detail': 'process did not finish'}
        rc = run_logged(command, directory / (name.lower().replace(' ', '-') + '.log'), env)
        detail = f'exit {rc}'
        if rc == 0 and validator:
            try:
                detail = validator()
            except (OSError, ValueError, KeyError) as exc:
                rc, detail = 1, str(exc)
        stages[name] = {'status': 'PASS' if rc == 0 else 'FAIL', 'detail': detail}
        report(directory, metadata, stages)
        return rc

    with tempfile.TemporaryDirectory(prefix='artemis-qc-') as temporary:
        try:
            stages['Preparation'] = {'status': 'FAIL', 'detail': 'preflight did not finish'}
            for command in ('ssh', 'jack_lsp'):
                if not shutil.which(command):
                    raise ValueError(f'Missing {command}; see DOCS/QC.md for bench setup.')
            jack = subprocess.run(['jack_lsp'], check=True, capture_output=True, text=True, timeout=10)
            required_ports = {f'system:capture_{i}' for i in range(2, 9)} | {f'system:playback_{i}' for i in range(1, 7)}
            missing = required_ports - set(jack.stdout.splitlines())
            if missing:
                raise ValueError('XR18 JACK ports missing: ' + ', '.join(sorted(missing)))
            check = subprocess.run([args.python, '-c', 'import numpy, sounddevice, mido; import ctypes; ctypes.CDLL("libjack.so.0")'],
                                   capture_output=True, text=True)
            if check.returncode:
                raise ValueError('Missing host dependencies: ' + check.stderr)
            # Resolve real audio/MIDI selectors before taking the pedal out of service.
            if run_logged([args.python, str(HARNESS / 'run_test.py'), 'list-devices'], directory / 'devices.log', env):
                raise ValueError('Audio/MIDI enumeration failed; see devices.log.')
            probe = ('import sys; sys.path.insert(0,sys.argv[1]); '
                     'from run_test import resolve_audio_device; from triggers import MidoTrigger; '
                     'index,device=resolve_audio_device(sys.argv[2]); '
                     'assert device["max_input_channels"] >= 8 and device["max_output_channels"] >= 2, '
                     '"Switching requires at least eight capture and two playback channels"; '
                     'trigger=MidoTrigger(sys.argv[3],int(sys.argv[4])); trigger.close()')
            if run_logged([args.python, '-c', probe, str(HARNESS), args.audio_device, args.midi_port,
                           str(args.midi_channel)], directory / 'bench-preflight.log', env):
                raise ValueError('XR18 audio/MIDI selection failed; see bench-preflight.log.')
            if not args.host:
                args.host = input('Artemis IP/hostname or final octet [artemis.local]: ').strip() or 'artemis.local'
            args.host = target_host(args.host, args.ip_prefix, args.user)
            metadata['Host'] = args.host
            remote = Session(args.host, str(Path(temporary) / 'ssh'))
            remote.connect()
            env['ARTEMIS_SSH_CONTROL_PATH'] = remote.control
            remote.run('mkdir', '-m', '700', remote_dir)
            for source_file in (Path(__file__).with_name('device_qc.py'), HARNESS / 'populate.py',
                                HARNESS / 'populate_worst_case.py', ROOT / 'src/houston/bin/xrun_test.py'):
                remote.upload(source_file, remote_dir + '/' + source_file.name)
            info = json.loads(remote.run('python3', helper, 'inspect', *common))
            metadata['Device Houston'] = info['houston']
            metadata['Device Houston revision'] = info.get('houston_revision', 'unavailable')
            metadata['CM5 serial'] = info.get('device_serial', 'unavailable')
            revision = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'],
                                      text=True, capture_output=True, check=False)
            metadata['Host checkout revision'] = revision.stdout.strip()
            source = source_archive(args.source_archive) if not info['test_archive'] else None
            if source and not info['test_archive']:
                remote.upload(source, remote_dir + '/source.zip')
                common += ['--source', remote_dir + '/source.zip']
                metadata['Source archive'] = str(source)
            attempted_prepare = True
            stage('Preparation', remote.command('python3', helper, 'prepare', *common))
            state = json.loads(remote.run('python3', helper, 'state', *common))
            (directory / 'device-state.json').write_text(json.dumps(state, indent=2) + '\n')
            metadata['Recovery archive'] = state.get('backup', 'unknown; see remote state.json')
            metadata['TEST archive'] = state.get('test_archive', '')
            if stages['Preparation']['status'] != 'PASS':
                raise RuntimeError('Fixture preparation failed; attempting automatic restoration.')
            control = directory / 'relay_control.json'
            if stage('Relay control', [args.python, str(HARNESS / 'relay_test.py'), 'generate-control', '--output', str(control)]):
                raise RuntimeError('Relay reference generation failed.')
            # Wrapper keeps the monitor PID and log outside the archived/restored data tree.
            script = (f'import os,sys,runpy; from pathlib import Path; '
                      f'Path({monitor_pid!r}).write_text(str(os.getpid())); '
                      f'sys.path.insert(0,{info["houston"]!r}); '
                      f'sys.argv=["xrun_test.py","--output",{monitor_log!r}]; '
                      f'runpy.run_path({(remote_dir + "/xrun_test.py")!r},run_name="__main__")')
            watcher_stream = (directory / 'xrun-monitor.log').open('w')
            watcher = subprocess.Popen(remote.command('python3', '-u', '-c', script), stdout=watcher_stream, stderr=subprocess.STDOUT)
            stages['Device XRUNs'] = {'status': 'FAIL', 'detail': 'monitor not finalized'}
            # Do not start stress until both production instances have baseline samples.
            for attempt in range(30):
                if watcher.poll() is not None:
                    raise RuntimeError('XRUN monitor exited before stress; see xrun-monitor.log.')
                raw = remote.run('python3', '-c', f'from pathlib import Path; p=Path({monitor_log!r}); print(p.read_text() if p.exists() else "")')
                samples = [json.loads(line) for line in raw.splitlines() if line.strip()]
                ready = {r.get('instance') for r in samples if r.get('type') == 'sample' and r.get('diagnostics', {}).get('available')}
                if ready == {'VL1', 'VL2'}:
                    break
                time.sleep(1)
            else:
                raise RuntimeError('Both device XRUN counters did not become available.')
            base = [args.python, str(HARNESS / 'run_test.py'), 'run', '--trigger', 'mido',
                    '--midi-port', args.midi_port, '--audio-device', args.audio_device,
                    '--artemis-host', args.host, '--midi-channel', str(args.midi_channel),
                    '--target-profile', 'release', '--repeats', '100', '--setlist', 'WORST_CASE',
                    '--worst-case', '--song-navigation', 'pc-menu', '--interval', '1.5',
                    '--song-interval', '1.5', '--calibration-settle', '1.0', '--setlist-wait', '3.0',
                    '--save-all-transitions']
            for name in ('Switching qualification', 'Relay coverage'):
                folder = directory / name.lower().replace(' ', '-')
                folder.mkdir()
                if name == 'Relay coverage':
                    print('\nSwitch to the relay wiring in scripts/preset_switching_test/RELAY_TEST.md.\n'
                          'Keep Aux 1 -> Input 1. Connect Aux 2..6 -> L1..L5 Returns;\n'
                          'L1..L5 Sends -> XR18 Inputs 2..6; outputs -> Inputs 7/8.\n'
                          'Disconnect the switching-test Aux 2 -> Artemis Input 2 cable.', flush=True)
                    input('Press Enter when the relay wiring and XR18 routing are ready: ')
                    command = [args.python, str(HARNESS / 'relay_test.py'), 'run', '--control', str(control),
                               '--results-dir', str(folder), '--midi-port', args.midi_port, '--midi-channel', str(args.midi_channel)]
                    def validate():
                        files = list(folder.glob('relay_switching_*/evaluation.json'))
                        result = json.loads(files[0].read_text()) if len(files) == 1 else {}
                        if not result.get('passed') or result.get('passed_presets') != 647:
                            raise ValueError('All 647 relay routes must pass.')
                        return '647/647 relay states passed'
                else:
                    command = base + ['--results-dir', str(folder)]
                    validate = lambda: verify_switching(folder)
                # A completed QC failure still allows the following phases to gather evidence.
                stage(name, command, validate)
                if watcher.poll() is not None:
                    raise RuntimeError('XRUN monitor stopped during measurements.')
        except KeyboardInterrupt:
            interrupted = True
            metadata['Error'] = 'Interrupted by operator'
            print('\nInterrupted; collecting evidence and restoring the original archive.', flush=True)
        except Exception as exc:
            metadata['Error'] = str(exc)
            print(f'QC error: {exc}', file=sys.stderr)
        finally:
            # Ignore repeated Ctrl-C only while collecting evidence and restoring data.
            previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
            try:
                if watcher is not None and remote:
                    try:
                        stop = (f'import os,signal; from pathlib import Path; p=int(Path({monitor_pid!r}).read_text()); '
                                f'cmd=Path(f"/proc/{{p}}/cmdline").read_bytes(); '
                                f'assert {monitor_log.encode()!r} in cmd; os.kill(p,signal.SIGTERM)')
                        remote.run('python3', '-c', stop, timeout=20)
                        watcher.wait(timeout=30)
                        raw = remote.run('cat', monitor_log, timeout=30)
                        path = directory / 'xruns.jsonl'
                        path.write_text(raw)
                        passed, detail, summary = evaluate_xruns(path)
                        stages['Device XRUNs'] = {'status': 'PASS' if passed else 'FAIL', 'detail': detail}
                        (directory / 'xruns-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
                    except Exception as exc:
                        stages['Device XRUNs'] = {'status': 'FAIL', 'detail': str(exc)}
                    finally:
                        if watcher.poll() is None:
                            watcher.terminate()
                            try:
                                watcher.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                watcher.kill()
                                watcher.wait()
                        watcher_stream.close()
                if attempted_prepare and remote:
                    try:
                        stage('Restoration', remote.command('python3', helper, 'restore', *common))
                        state = remote.run('python3', helper, 'state', *common)
                        (directory / 'device-state.json').write_text(state)
                        metadata['Recovery archive'] = json.loads(state).get('backup', 'not created')
                    except Exception as exc:
                        stages['Restoration'] = {'status': 'FAIL', 'detail': str(exc)}
                metadata['Finished (UTC)'] = now()
                metadata['Remote recovery state'] = remote_dir + '/state.json'
                passed = report(directory, metadata, stages)
                if remote:
                    remote.close()
            finally:
                signal.signal(signal.SIGINT, previous)
    print(f'QC {"PASS" if passed else "FAIL"}: {directory / "QC.md"}')
    return 130 if interrupted else 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
