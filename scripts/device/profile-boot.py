#!/usr/bin/env python3
"""Read-only CM5 boot capture; compare distinct boots without confusing UI and targets."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time
from urllib.request import ProxyHandler, build_opener

UNITS = (
    'graphical.target', 'multi-user.target', 'network-online.target',
    'systemd-user-sessions.service', 'plymouth-start.service', 'basic.target',
    'artemis-audio-codec-init.service', 'artemis-audio-irq-audit.service',
    'artemis-jack.service', 'artemis-guitarix@vl1.service', 'artemis-guitarix@vl2.service',
    'artemis-usb-transfer.service', 'artemis-kiosk.service', 'artemis-splash-handoff.service',
    'artemis-rauc-mark-good.service', 'NetworkManager.service', 'NetworkManager-wait-online.service',
    'systemd-networkd.service', 'systemd-networkd-wait-online.service',
    'cloud-init-main.service', 'cloud-config.service', 'cloud-final.service',
)
PROPERTIES = ('Id', 'LoadState', 'ActiveState', 'SubState', 'Result', 'NRestarts', 'After', 'Before',
              'ExecMainStartTimestampMonotonic', 'InactiveExitTimestampMonotonic', 'ActiveEnterTimestampMonotonic', 'InactiveEnterTimestampMonotonic')


def command(*args: str, timeout: float = 10) -> dict:
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {'returncode': result.returncode, 'stdout': result.stdout.strip(), 'stderr': result.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'returncode': None, 'stdout': '', 'stderr': str(exc)}


def properties(text: str) -> dict:
    return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)


def milliseconds(value: str | None) -> float | None:
    try:
        number = int(value or '0')
        return round(number / 1000, 3) if number > 0 else None
    except ValueError:
        return None


def metrics(report: dict) -> dict:
    units = report['units']
    def active(name):
        return milliseconds(units.get(name, {}).get('ActiveEnterTimestampMonotonic'))
    return {
        'kernelToUserspaceMs': milliseconds(report['manager'].get('UserspaceTimestampMonotonic')),
        'systemdFinishedMs': milliseconds(report['manager'].get('FinishTimestampMonotonic')),
        'graphicalTargetMs': active('graphical.target'),
        'kioskStartedMs': milliseconds(units.get('artemis-kiosk.service', {}).get('ExecMainStartTimestampMonotonic')),
        'launchpadRenderedMs': report.get('launchpad', {}).get('readyAtBootMs'),
        'jackActiveMs': active('artemis-jack.service'),
        'guitarixVl1ActiveMs': active('artemis-guitarix@vl1.service'),
        'guitarixVl2ActiveMs': active('artemis-guitarix@vl2.service'),
        'bootAcceptedMs': active('artemis-rauc-mark-good.service'),
    }


def compare(before: dict, after: dict) -> dict:
    if not before.get('bootId') or not after.get('bootId') or before['bootId'] == after['bootId']:
        raise ValueError('Before/after comparison requires two different boot IDs.')
    return {key: {'beforeMs': value, 'afterMs': after['metrics'][key],
                  'savedMs': round(value - after['metrics'][key], 3)}
            for key, value in before['metrics'].items()
            if isinstance(value, (int, float)) and isinstance(after['metrics'].get(key), (int, float))}


def capture() -> dict:
    boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    report = {'schema': 1, 'bootId': boot_id, 'capturedAt': datetime.now(timezone.utc).isoformat(),
              'units': {}, 'diagnostics': {}, 'launchpad': {}}
    try:
        report['model'] = Path('/proc/device-tree/model').read_text().rstrip('\0')
    except OSError:
        report['model'] = 'unavailable'
    manager = command('systemctl', 'show', '--property=UserspaceTimestampMonotonic,FinishTimestampMonotonic,FirmwareTimestampMonotonic,LoaderTimestampMonotonic')
    report['manager'] = properties(manager['stdout'])
    report['diagnostics']['manager'] = manager
    unit_result = command('systemctl', 'show', *UNITS, '--property=' + ','.join(PROPERTIES))
    for block in unit_result['stdout'].split('\n\n'):
        row = properties(block)
        if row.get('Id'):
            report['units'][row['Id']] = row
    report['diagnostics']['units'] = unit_result
    for name, args in {
        'time': ('systemd-analyze', 'time'),
        'criticalChain': ('systemd-analyze', 'critical-chain', 'artemis-kiosk.service', 'graphical.target'),
        'blame': ('systemd-analyze', 'blame'),
        'failed': ('systemctl', '--failed', '--no-pager'),
        'networkdLinks': ('networkctl', 'list', '--no-pager'),
        'audioJournal': ('journalctl', '-q', '-b', '-o', 'short-monotonic', '--no-pager', '-n', '160',
                         '-u', 'artemis-jack', '-u', 'artemis-guitarix@vl1', '-u', 'artemis-guitarix@vl2'),
    }.items():
        report['diagnostics'][name] = command(*args)
    try:
        started = time.monotonic()
        with build_opener(ProxyHandler({})).open('http://127.0.0.1:8764/api/ui-ready', timeout=2) as response:
            payload = json.loads(response.read(16385))
        finished = time.monotonic()
        if payload.get('bootId') == boot_id and payload.get('ready') is True:
            # New Launchpad publishes the exact instant; older versions permit
            # an estimate whose error is bounded by the local request duration.
            exact = payload.get('readyAtMonotonicSeconds')
            ready_at = float(exact) if exact is not None else (started + finished) / 2 - float(payload['readyForSeconds'])
            report['launchpad'] = {'readyAtBootMs': round(ready_at * 1000, 3),
                                   'estimated': exact is None, 'requestDurationMs': round((finished - started) * 1000, 3)}
        else:
            report['launchpad'] = {'error': 'No rendered Launchpad from the current boot.'}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        report['launchpad'] = {'error': str(exc)}
    report['metrics'] = metrics(report)
    report['notes'] = [
        'All absolute milestones use kernel monotonic time, not power-on time.',
        'Zero firmware/loader timestamps mean unmeasured; they do not prove zero firmware cost.',
        'Service-active timestamps are not proof of audible output; restarts replace the previous activation timestamp.',
        'Graphical target includes boot acceptance checks and is not the first rendered frame.',
    ]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    report = capture()
    if args.compare:
        try:
            report['comparison'] = compare(json.loads(args.compare.read_text()), report)
        except ValueError as exc:
            parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report.get('comparison', report['metrics']), indent=2))
    print(f'Boot report: {args.output}')


if __name__ == '__main__':
    main()
