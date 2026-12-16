#!/usr/bin/env python3
"""Device-side QC preparation. Invoked over the runner's authenticated SSH session."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import zipfile


def api(path, body=None):
    request = Request('http://127.0.0.1:8764' + path,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=600) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f'Launchpad {path}: {exc.read().decode("utf-8", "replace")}') from exc
    if not result.get('ok'):
        raise RuntimeError(str(result))
    return result


def find_houston(explicit=''):
    candidates = [Path(explicit)] if explicit else [
        Path.home() / 'artemis-os/src/houston', Path.home() / 'houston',
        Path('/home/artemis/artemis-os/src/houston'),
        Path('/home/dev/artemis-os/src/houston'), Path('/opt/artemis/src/houston')]
    for path in candidates:
        if (path / 'backend/server.py').is_file():
            return path.resolve()
    raise RuntimeError('Cannot locate device Houston; pass --houston-dir.')


def test_archive(archives):
    # Exact label, including Launchpad's timestamp and collision suffix formats.
    matches = [row['name'] for row in archives if re.fullmatch(
        r'artemis-houston-TEST(?:-\d{6}-\d{4}(?:-\d+)?)?\.zip', row['name'])]
    return sorted(matches, reverse=True)[0] if matches else None


def extract_assets(source, destination):
    """Only import NAM/IR libraries, never unrelated user state or executable files."""
    count = 0
    with zipfile.ZipFile(source) as archive:
        for member in archive.infolist():
            path = PurePosixPath(member.filename)
            if path.is_absolute() or '..' in path.parts or stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError(f'Unsafe archive member: {member.filename}')
            parts = path.parts
            if parts[:2] == ('houston', 'data'):
                parts = parts[2:]
            elif parts[:1] == ('data',):
                parts = parts[1:]
            if not parts or parts[0] not in {'NAM', 'IR'} or member.is_dir():
                continue
            if path.suffix.lower() not in {'.nam', '.wav', '.wave', '.aif', '.aiff', '.flac'}:
                continue
            target = destination.joinpath(*parts)
            # Refuse library symlinks left in the current user partition.
            if any(parent.is_symlink() for parent in [target, *target.parents]):
                raise ValueError(f'Symlink in asset destination: {target}')
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as incoming, target.open('wb') as outgoing:
                shutil.copyfileobj(incoming, outgoing)
            count += 1
    if not count:
        raise ValueError('Source archive contains no NAM/IR assets in houston/data, data, or its root.')
    return count


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def archive_template(source, destination):
    """Use a source archive's preset/mixer pair when commissioning an empty pedal."""
    with zipfile.ZipFile(source) as archive:
        names = set(archive.namelist())
        choices = []
        for name in names:
            path = PurePosixPath(name)
            if path.name != 'preset.json' or path.is_absolute() or '..' in path.parts:
                continue
            if 'presets' not in path.parts or str(path.parent / 'mixer.json') not in names:
                continue
            choices.append(path)
        if not choices:
            return None
        selected = min(choices, key=lambda path: (path.parent.name not in {'test', '000'}, str(path)))
        destination.mkdir(parents=True, exist_ok=True)
        for name in ('preset.json', 'mixer.json'):
            (destination / name).write_bytes(archive.read(str(selected.parent / name)))
    return destination


def stop_houston(houston):
    # Normal handoff closes the backend/browser and releases Launchpad storage leases.
    environment = dict(os.environ)
    launchpad = houston.parent / 'launchpad'
    if (launchpad / 'start_launchpad.sh').is_file():
        environment['LAUNCHPAD_DIR'] = str(launchpad)
    subprocess.run(['bash', str(houston / 'bin/return_to_launchpad.sh')],
                   check=True, timeout=180, env=environment, stdout=sys.stderr, stderr=sys.stderr)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            with urlopen('http://127.0.0.1:8765/health', timeout=1):
                pass
        except OSError:
            return
        time.sleep(0.25)
    raise RuntimeError('Houston is still running; archive operation refused.')


def start_houston():
    api('/api/apps/houston/launch', {})
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            with urlopen('http://127.0.0.1:8765/health', timeout=2) as response:
                if json.load(response).get('ok'):
                    return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError('Houston did not become healthy after launch.')


def save_state(path, state):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=2) + '\n')
    temporary.replace(path)
    print(json.dumps(state), flush=True)


def prepare(args, houston, state_path):
    root = Path(args.data_root).resolve()
    state = {'houston': str(houston), 'data_root': str(root), 'backup': None,
             'restored': False, 'fixture_ready': False}
    save_state(state_path, state)
    stop_houston(houston)
    state['backup'] = api('/api/storage/archive', {'name': 'PRE-QC-' + args.run_id})['archive']['name']
    # Save recovery information BEFORE changing any data.
    save_state(state_path, state)
    selected = test_archive(api('/api/storage/archives')['archives'])
    if selected:
        api('/api/storage/restore', {'archive': selected})
        state['test_archive'] = selected
    else:
        if args.source:
            state['imported_assets'] = extract_assets(Path(args.source), root)
        # Reuse the checkout's current generator against the installed Houston models.
        sys.path.insert(0, str(houston))
        fixture = load_module('qc_worst_case', Path(__file__).with_name('populate_worst_case.py'))
        relay = load_module('qc_relay_population', Path(__file__).with_name('populate.py'))
        candidates = [root / 'presets/test', root / 'presets/000']
        candidates += [path.parent for path in sorted((root / 'presets').rglob('preset.json'))]
        template = Path(args.template) if args.template else next(
            (p for p in candidates if (p / 'preset.json').is_file() and (p / 'mixer.json').is_file()), None)
        if template is None and args.source:
            template = archive_template(Path(args.source), state_path.parent / 'source-template')
        if template is None:
            raise RuntimeError('No mixer template preset found; supply --template (device bundle path).')
        # Build and validate all stress documents before replacing any fixture objects.
        documents = fixture.build_documents(root, template)
        from models.objects.base.mixer import Mixer
        from backend.midi_map import write_midi_map
        mixer = Mixer.from_dict(json.loads((template / 'mixer.json').read_text()))
        for channel in mixer.channels:
            channel['mute'] = channel['solo'] = False
        mixer.global_mute = False
        mixer.use_ch1 = mixer.use_ch2 = True
        # Dedicated physical loop metadata, independent of a customer's pedalboard.
        real_paths = []
        from models.objects.base.lib.real_pedal import RealPedal
        for index in range(1, 6):
            path = root / 'real-pedals' / f'qc-l{index}.json'
            real_paths.append(str(path))
            documents[path] = RealPedal(name=f'L{index}', path=str(path), loop_id=f'L{index}', slot_index=index-1).to_dict()
        relay_documents = relay.build_preset_documents(root, timestamp='00:00_01-01-2000',
            preset_template={}, real_config_template={'data': real_paths}, mixer_template=mixer.to_dict())
        for bundle in relay_documents:
            documents.update(bundle)
        # Remove unrelated content only after backup and successful generation.
        for folder in ('presets', 'songs', 'setlists'):
            if (root / folder).exists():
                shutil.rmtree(root / folder)
        fixture.write_documents(documents)
        relay._validate_midi_map(write_midi_map(root), root)
    # Ensure physical MIDI is active; these settings are restored with the backup.
    midi_path = root / 'objects/midi-in-state.json'
    midi = json.loads(midi_path.read_text()) if midi_path.exists() else {'payload': {}}
    payload = midi.setdefault('payload', {})
    payload.update(mode='thru', channel=args.midi_channel)
    midi_path.parent.mkdir(parents=True, exist_ok=True)
    midi_path.write_text(json.dumps(midi, indent=2) + '\n')
    if not selected:
        state['test_archive'] = api('/api/storage/archive', {'name': 'TEST'})['archive']['name']
    state['fixture_ready'] = True
    save_state(state_path, state)
    start_houston()
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['inspect', 'prepare', 'restore', 'state'])
    parser.add_argument('--houston-dir', default='')
    parser.add_argument('--data-root', default='/data/artemis/houston/data')
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--source', default='')
    parser.add_argument('--template', default='')
    parser.add_argument('--midi-channel', type=int, default=1)
    args = parser.parse_args()
    state_path = Path(__file__).with_name('state.json')
    if args.action == 'state':
        print(state_path.read_text() if state_path.exists() else '{}')
        return
    houston = find_houston(args.houston_dir)
    if args.action == 'inspect':
        if Path(args.data_root).resolve() != Path('/data/artemis/houston/data'):
            raise ValueError('Launchpad archives require the production /data/artemis/houston/data root.')
        with urlopen('http://127.0.0.1:8765/health', timeout=5) as response:
            if not json.load(response).get('ok'):
                raise RuntimeError('Open Houston on the pedal before starting QC.')
        revision = subprocess.run(['git', '-C', str(houston), 'rev-parse', 'HEAD'],
                                  text=True, capture_output=True, check=False)
        serial_path = Path('/sys/firmware/devicetree/base/serial-number')
        print(json.dumps({'houston': str(houston), 'houston_revision': revision.stdout.strip(),
            'device_serial': serial_path.read_text().strip('\x00\n') if serial_path.exists() else 'unavailable',
            'platform': platform.platform(),
            'test_archive': test_archive(api('/api/storage/archives')['archives'])}))
    elif args.action == 'prepare':
        prepare(args, houston, state_path)
    else:
        state = json.loads(state_path.read_text())
        if not state.get('backup'):
            start_houston()
            print(json.dumps({'restored': True, 'note': 'No data changes preceded backup creation.'}))
            return
        stop_houston(houston)
        api('/api/storage/restore', {'archive': state['backup']})
        state['restored'] = True
        save_state(state_path, state)
        start_houston()


if __name__ == '__main__':
    main()
