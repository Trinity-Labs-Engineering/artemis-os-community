#!/usr/bin/env python3
"""MIDI-only relay coverage using independently tagged physical loop returns.

The six feed frequencies identify the input and L1..L5 returns. A send must
contain its predecessor's tag; each output must contain its bus's final tag.
No audio feedback, level calibration, DSP or firmware-write RPC is involved.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import time
import urllib.request

import numpy as np

from populate import _decode_state_code, ordered_state_codes, route_slot_code_map
from relay_jack import RelayJackClient
from relay_test import ExhaustiveMidiSender, csv_tuple
from relay_signatures import write_json_atomic

FREQUENCIES = (251, 347, 461, 593, 733, 887)
CHANNELS = ('l1_send', 'l2_send', 'l3_send', 'l4_send', 'l5_send', 'output_1', 'output_2')
CAPTURE_PORTS = tuple(f'X18/XR18 Multichannel:capture_AUX{i}' for i in range(1, 8))
PLAYBACK_PORTS = tuple(f'X18/XR18 Multichannel:playback_AUX{i}' for i in range(6))


def expected_tags(code: str) -> tuple[int | None, ...]:
    a, b = _decode_state_code(code)
    taps = [None] * 5
    outputs = []
    for chain in (a, b):
        previous = 0
        for loop in chain:
            taps[loop - 1] = previous
            previous = loop
        outputs.append(previous)
    return tuple(taps + outputs)


def effective_state(route: dict) -> str:
    a, b = _decode_state_code(route_slot_code_map()[route['routeSlots']])
    bypass = {loop for loop, mask in ((1, 64), (2, 128)) if route['routeMisc'] & mask}
    return ''.join(str(i) for i in a if i not in bypass).ljust(5, '0') + ''.join(str(i) for i in b if i not in bypass).ljust(3, '0')


def route_matches(state: dict, code: str) -> bool:
    route = state.get('applied') or {}
    try:
        return (state.get('status') == 'known' and not state.get('lastError')
                and route.get('routeIov') == 26 and route.get('virtualRoute') == {'v1': 0, 'v2': 0}
                and not (route['routeMisc'] & 0x33) and effective_state(route) == code)
    except (KeyError, ValueError):
        return False


def shared_frequency_scale(windowed: np.ndarray, rate: int, window_sum: float) -> float:
    """Estimate a common playback/capture offset without consulting the expected route."""
    # A 0.7% shift puts the 887 Hz tag near the first null of a 300 ms Hann
    # measurement. Only adjust when independent tags corroborate the same shift.
    size = 1 << (2 * len(windowed) - 1).bit_length()
    spectrum = np.abs(np.fft.rfft(windowed, n=size, axis=0))
    candidates = []
    strong = 0
    for channel in spectrum.T:
        peak = int(channel.argmax())
        if channel[peak] * 2 / window_sum < 10 ** (-60 / 20):
            continue
        strong += 1
        if peak == 0 or peak == len(channel) - 1:
            continue
        left, centre, right = np.log(np.maximum(channel[peak-1:peak+2], 1e-12))
        curvature = left - 2 * centre + right
        if curvature >= 0:
            continue
        frequency = (peak + .5 * (left - right) / curvature) * rate / size
        tag = min(FREQUENCIES, key=lambda hz: abs(hz - frequency))
        ratio = frequency / tag
        if abs(ratio - 1) <= .01:
            candidates.append((tag, ratio))
    if len(candidates) < 2:
        return 1.
    median = float(np.median([ratio for _, ratio in candidates]))
    agreeing = [(tag, ratio) for tag, ratio in candidates if abs(ratio - median) <= .001]
    if len(agreeing) * 3 < strong * 2 or len({tag for tag, _ in agreeing}) < 2:
        return 1.
    scale = float(np.median([ratio for _, ratio in agreeing]))
    return scale if abs(scale - 1) >= .001 else 1.


def analyse(audio: np.ndarray, rate: int) -> dict:
    if len(audio) < rate // 10 or audio.shape[1] != 7:
        raise RuntimeError('Insufficient seven-channel audio for a measurement')
    window = np.hanning(len(audio))
    windowed = audio * window[:, None]
    scale = shared_frequency_scale(windowed, rate, window.sum())
    # Use one frequency grid for all seven channels, never tune to an expected tag.
    basis = np.exp(-2j * np.pi * np.arange(len(audio))[:, None] * np.array(FREQUENCIES) * scale / rate)
    amplitudes = np.abs(windowed.T @ basis) * 2 / window.sum()
    db = 20 * np.log10(np.maximum(amplitudes, 1e-12))
    rms = np.sqrt(np.mean(audio.astype(np.float64) ** 2, axis=0))
    dominant = np.argmax(db, axis=1)
    ordered = np.sort(db, axis=1)
    return {'frames': len(audio), 'frequency_scale': scale, 'tone_dbfs': db.round(3).tolist(),
            'rms_dbfs': (20 * np.log10(np.maximum(rms, 1e-12))).round(3).tolist(),
            'peak': np.max(np.abs(audio), axis=0).round(6).tolist(),
            'dominant_tags': dominant.tolist(),
            'separation_db': (ordered[:, -1] - ordered[:, -2]).round(3).tolist()}


def evaluate(code: str, measurement: dict, *, minimum_db=-70., separation_db=20., silence_db=-75.) -> list[str]:
    errors = []
    for i, tag in enumerate(expected_tags(code)):
        name = CHANNELS[i]
        if measurement['peak'][i] >= .98:
            errors.append(f'{name}: clipping')
        if tag is None:
            if measurement['rms_dbfs'][i] > silence_db:
                errors.append(f'{name}: bypassed send is not silent ({measurement["rms_dbfs"][i]:.1f} dBFS)')
            continue
        actual = measurement['dominant_tags'][i]
        level = measurement['tone_dbfs'][i][tag]
        gap = measurement['separation_db'][i]
        if actual != tag:
            errors.append(f'{name}: expected {FREQUENCIES[tag]} Hz tag, strongest was {FREQUENCIES[actual]} Hz')
        elif level < minimum_db:
            errors.append(f'{name}: {FREQUENCIES[tag]} Hz tag at {level:.3f} dBFS, below {minimum_db:g} dBFS')
        elif gap < separation_db:
            errors.append(f'{name}: tag separation {gap:.3f} dB, below {separation_db:g} dB')
    return errors


class ToneClient(RelayJackClient):
    def __init__(self, amplitude: float):
        self.frame = 0
        self.recording = False
        self.chunks = []
        self.capture_lock = threading.Lock()
        self.gates = np.ones(6)
        super().__init__(client_name='artemis_relay_tags', loop_gains_db=(0.,) * 5,
                         source_frequency_hz=FREQUENCIES[0], source_amplitude=amplitude,
                         reference_mode=False)

    def _process(self, frames, _argument):
        try:
            captures = np.column_stack([self._buffer(p, frames) for p in self.capture_ports])
            with self.capture_lock:
                if self.recording:
                    self.chunks.append(captures)
            samples = self.source_amplitude * self.gates * np.sin(
                2 * np.pi * np.arange(self.frame, self.frame + frames)[:, None]
                * np.array(FREQUENCIES) / self.sample_rate)
            for i, port in enumerate(self.feed_ports):
                self._buffer(port, frames)[:] = samples[:, i]
            self.frame += frames
            return 0
        except Exception as exc:
            self.callback_error = str(exc)
            self.running = False
            return 1

    def measure(self, seconds: float) -> tuple[dict, np.ndarray]:
        before = self.xrun_count
        with self.capture_lock:
            self.chunks = []
            self.recording = True
        try:
            time.sleep(seconds)
        finally:
            with self.capture_lock:
                self.recording = False
                chunks = self.chunks
                self.chunks = []
        if self.callback_error or not self.running or not chunks:
            raise RuntimeError(f'Audio capture failed: {self.callback_error or "no frames/server stopped"}')
        audio = np.concatenate(chunks)
        result = analyse(audio, self.sample_rate)
        result['xruns'] = self.xrun_count - before
        return result, audio


class Houston:
    def __init__(self, url):
        self.url = url

    def rpc(self, method, params=None):
        request = urllib.request.Request(self.url, data=json.dumps({'method': method, 'params': params or {}}).encode(),
                                         headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.load(response)
        if not payload.get('ok'):
            raise RuntimeError(payload)
        return payload['result']

    def route(self):
        return self.rpc('runtime.firmwareRoute.status')['firmwareRouteState']


def validate_manifest(manifest, midi_map):
    entries = manifest['entries']
    if [e['state_code'] for e in entries] != ordered_state_codes():
        raise ValueError('Manifest must contain the complete ordered set of 647 states')
    lookup = {e['targetPath']: e for e in midi_map if e.get('action') == 'load_preset'}
    for entry in entries:
        actual = lookup.get(entry['path'], {})
        if any(actual.get(k) != entry['midi'][k] for k in ('controller', 'value')):
            raise ValueError(f'Stale MIDI mapping for {entry["path"]}; regenerate the manifest')
    if len({(e['midi']['controller'], e['midi']['value']) for e in entries}) != 647:
        raise ValueError('Duplicate MIDI addresses')
    if len({expected_tags(e['state_code']) for e in entries}) != 647:
        raise ValueError('Tone signatures are not unique')


def send(sender, address):
    sender._port.send(sender._mido.Message('control_change', channel=sender.channel - 1,
                                         control=address['controller'], value=address['value']))


def select(sender, houston, entry, timeout):
    started = time.monotonic()
    send(sender, entry['midi'])
    state = {}
    while time.monotonic() - started < timeout:
        state = houston.route()
        if route_matches(state, entry['state_code']):
            return state, round((time.monotonic() - started) * 1000, 1), []
        time.sleep(.05)
    return state, round((time.monotonic() - started) * 1000, 1), ['Houston route acknowledgement did not match the requested active topology']


def save_summary(destination: Path, document: dict) -> str:
    rows = document['entries']
    levels, separations, inactive_levels = [], [], []
    with (destination / 'measurements.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['preset', 'state_code', 'cc', 'value', 'passed', 'channel',
                         'expected_hz', 'measured_tag_hz', 'expected_tone_dbfs',
                         'separation_db', 'rms_dbfs', 'errors', 'frequency_scale'])
        for row in rows:
            measurement = row['measurement']
            for index, tag in enumerate(row['expected_tags']):
                if tag is None:
                    inactive_levels.append(measurement['rms_dbfs'][index])
                else:
                    levels.append(measurement['tone_dbfs'][index][tag])
                    separations.append(measurement['separation_db'][index])
                writer.writerow([row['name'], row['state_code'], row['midi']['controller'],
                                 row['midi']['value'], row['passed'], CHANNELS[index],
                                 '' if tag is None else FREQUENCIES[tag],
                                 FREQUENCIES[measurement['dominant_tags'][index]],
                                 '' if tag is None else measurement['tone_dbfs'][index][tag],
                                 measurement['separation_db'][index], measurement['rms_dbfs'][index],
                                 '; '.join(row['errors']), measurement.get('frequency_scale', 1.)])
    summary = {
        'measured_states': len(rows), 'passed': document['passed'], 'failed': document['failed'],
        'exhaustive': document['exhaustive'],
        'five_active_states_passed': sum(row['passed'] and sum(c != '0' for c in row['state_code']) == 5 for row in rows),
        'minimum_expected_tone_dbfs': min(levels) if levels else None,
        'minimum_tag_separation_db': min(separations) if separations else None,
        'maximum_inactive_send_dbfs': max(inactive_levels) if inactive_levels else None,
        'jack_xruns_total': document.get('jack_xruns_total'),
        'capture_xruns': sum(row['measurement']['xruns'] for row in rows),
        'frequency_adjusted_captures': sum(row['measurement'].get('frequency_scale', 1.) != 1. for row in rows),
    }
    write_json_atomic(destination / 'summary.json', summary)
    text = (f"Measured {len(rows)}/647 states; {document['passed']} passed, {document['failed']} failed. "
            f"Exhaustive: {document['exhaustive']}.\n"
            f"All-five-active arrangements passed: {summary['five_active_states_passed']}/240.\n"
            f"Minimum tag separation: {summary['minimum_tag_separation_db']} dB (required 20 dB).\n"
            f"Minimum expected tone: {summary['minimum_expected_tone_dbfs']} dBFS (required -70 dBFS).\n"
            f"Maximum inactive send: {summary['maximum_inactive_send_dbfs']} dBFS (limit -75 dBFS).\n"
            f"Capture xruns: {summary['capture_xruns']}; total JACK xruns: {summary['jack_xruns_total']}.\n"
            f"Shared frequency adjustment used on {summary['frequency_adjusted_captures']} captures.\n"
            "This is steady-state routing coverage, not switching-latency qualification.\n")
    failures = [row for row in rows if row['errors']]
    if failures:
        first = failures[0]
        text += f"First failure: preset {first['name']} ({first['state_code']}) — {'; '.join(first['errors'])}\n"
    (destination / 'results.txt').write_text(text)
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--rpc-url', default='http://127.0.0.1:18765/rpc')
    parser.add_argument('--results-dir', type=Path, default=Path(__file__).parent / 'results')
    parser.add_argument('--midi-port', default='X18/XR18')
    parser.add_argument('--midi-channel', type=int, default=1)
    parser.add_argument('--capture-ports', default=','.join(CAPTURE_PORTS))
    parser.add_argument('--playback-ports', default=','.join(PLAYBACK_PORTS))
    parser.add_argument('--amplitude', type=float, default=.02)
    parser.add_argument('--settle', type=float, default=.3)
    parser.add_argument('--measure', type=float, default=.3)
    parser.add_argument('--timeout', type=float, default=5.)
    parser.add_argument('--indices', help='Optional comma-separated subset for calibration/rechecks')
    parser.add_argument('--restore-path', help='Original preset to reload by MIDI on exit')
    args = parser.parse_args(argv)
    if args.measure < .1 or args.settle < 0 or args.timeout <= 0:
        parser.error('Measurement must be >= 0.1s, settle >= 0, and timeout > 0')
    manifest = json.loads(args.manifest.read_text())
    houston = Houston(args.rpc_url)
    midi_map = houston.rpc('midi.map.get')['midiMap']['entries']
    validate_manifest(manifest, midi_map)
    restore = next((e for e in midi_map if e.get('targetPath') == args.restore_path), None)
    if args.restore_path and restore is None:
        parser.error('Restore preset is absent from the live MIDI map')
    indices = list(map(int, args.indices.split(','))) if args.indices else list(range(647))
    if len(set(indices)) != len(indices) or not all(0 <= i < 647 for i in indices):
        parser.error('Indices must be distinct integers in 0..646')
    destination = args.results_dir / ('tones_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
    destination.mkdir(parents=True, exist_ok=False)
    capture = csv_tuple(args.capture_ports, 7, '--capture-ports')
    playback = csv_tuple(args.playback_ports, 6, '--playback-ports')
    document = {'schema_version': 1, 'method': 'independent_return_frequency_tags',
                'created_at': datetime.now(timezone.utc).isoformat(), 'complete': False,
                'frequencies_hz': FREQUENCIES, 'channels': CHANNELS,
                'config': {**vars(args), 'manifest': str(args.manifest), 'results_dir': str(args.results_dir)},
                'capture_ports': capture, 'playback_ports': playback,
                'before': houston.route(), 'entries': []}
    write_json_atomic(destination / 'manifest.json', manifest)
    # A deterministic control table, independently checked for 647 unique signatures.
    write_json_atomic(destination / 'control.json', {'frequencies_hz': FREQUENCIES, 'entries': [
        {'state_code': e['state_code'], 'expected_tags': expected_tags(e['state_code'])} for e in manifest['entries']]})
    sender = None
    print(f'Results: {destination}', flush=True)
    try:
        sender = ExhaustiveMidiSender(args.midi_port, args.midi_channel)
        with ToneClient(args.amplitude) as client:
            client.activate()
            client.connect_physical_ports(capture, playback)
            document['sample_rate'] = client.sample_rate
            time.sleep(.3)
            for count, index in enumerate(indices, 1):
                entry = manifest['entries'][index]
                state, elapsed, errors = select(sender, houston, entry, args.timeout)
                time.sleep(args.settle)
                measurement, audio = client.measure(args.measure)
                errors += evaluate(entry['state_code'], measurement)
                if measurement['xruns']:
                    errors.append('JACK xrun during capture')
                after = houston.route()
                if not route_matches(after, entry['state_code']):
                    errors.append('Houston route changed during measurement')
                row = {**entry, 'expected_tags': expected_tags(entry['state_code']),
                       'route': state, 'route_after': after, 'ack_ms': elapsed,
                       'measurement': measurement, 'errors': errors, 'passed': not errors}
                document['entries'].append(row)
                if errors:
                    np.save(destination / f'failure-{index:03d}.npy', audio)
                if count % 10 == 0 or errors or count == len(indices):
                    write_json_atomic(destination / 'run.json', document)
                    print(f'{count}/{len(indices)} measured; {sum(not e["passed"] for e in document["entries"])} failed; latest {entry["name"]} {entry["state_code"]}: {"; ".join(errors) if errors else "PASS"}', flush=True)
            document['jack_xruns_total'] = client.xrun_count
        document['complete'] = True
    except BaseException as exc:
        document['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        # Leaving the JACK context removes the test tones before restoration.
        if sender:
            try:
                if restore:
                    send(sender, restore)
                    time.sleep(1)
                    document['restored_route'] = houston.route()
            except Exception as exc:
                document['restoration_error'] = str(exc)
            finally:
                sender.close()
        document['finished_at'] = datetime.now(timezone.utc).isoformat()
        document['passed'] = sum(e['passed'] for e in document['entries'])
        document['failed'] = sum(not e['passed'] for e in document['entries'])
        document['exhaustive'] = document['complete'] and set(indices) == set(range(647))
        write_json_atomic(destination / 'run.json', document)
        text = save_summary(destination, document)
        print(text, flush=True)
    return 0 if document['complete'] and not document['failed'] and not document.get('restoration_error') else 1


if __name__ == '__main__':
    raise SystemExit(main())
