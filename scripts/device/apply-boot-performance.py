#!/usr/bin/env python3
"""Preview/apply the CM5 boot-order fix; never restart services or reboot."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import difflib
import json
import os
from pathlib import Path
import subprocess

UNIT_DIR = Path('etc/systemd/system')
AUDIO_UNITS = ('artemis-jack.service', 'artemis-guitarix@.service')
WAIT_UNIT = 'systemd-networkd-wait-online.service'
PATHS = tuple(str(UNIT_DIR / name) for name in (*AUDIO_UNITS, WAIT_UNIT))


def optimized_unit(text: str) -> str:
    if '[Service]' not in text:
        raise ValueError('Expected a systemd service unit.')
    lines = []
    for line in text.splitlines():
        if line.startswith('Before='):
            peers = [peer for peer in line.split('=', 1)[1].split() if peer != 'artemis-kiosk.service']
            if peers:
                lines.append('Before=' + ' '.join(peers))
        elif not line.startswith('TimeoutStartSec='):
            lines.append(line)
        if line == '[Service]':
            lines.append('TimeoutStartSec=15')
    return '\n'.join(lines) + '\n'


def snapshot(root: Path) -> dict:
    result = {}
    for relative in PATHS:
        path = root / relative
        if path.is_symlink():
            result[relative] = {'link': os.readlink(path)}
        elif path.exists():
            result[relative] = {'text': path.read_text(), 'mode': path.stat().st_mode & 0o777}
        else:
            result[relative] = {'absent': True}
    return result


def plan(original: dict) -> dict:
    result = dict(original)
    for relative in PATHS[:2]:
        if 'text' not in original[relative]:
            raise ValueError(f'Expected a regular installed unit: {relative}')
        result[relative] = {**original[relative], 'text': optimized_unit(original[relative]['text'])}
    result[PATHS[2]] = {'link': '/dev/null'}
    return result


def write_snapshot(root: Path, files: dict) -> None:
    if set(files) != set(PATHS):
        raise ValueError('Backup does not contain exactly the three managed unit paths.')
    for relative, record in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if record.get('absent'):
            target.unlink(missing_ok=True)
            continue
        temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
        try:
            if 'link' in record:
                temporary.symlink_to(record['link'])
            else:
                temporary.write_text(record['text'])
                temporary.chmod(record.get('mode', 0o644))
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def check_live_network_owner() -> None:
    subprocess.run(['systemctl', 'is-active', '--quiet', 'NetworkManager.service'], check=True, timeout=5)
    result = subprocess.run(['networkctl', 'list', '--json=short'], capture_output=True, text=True, check=True, timeout=5)
    interfaces = json.loads(result.stdout).get('Interfaces')
    if not isinstance(interfaces, list) or not interfaces or any(link.get('AdministrativeState') != 'unmanaged' for link in interfaces):
        raise ValueError('networkd may manage an interface; refusing to mask its online wait.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Install with a persistent backup; default is preview only.')
    parser.add_argument('--restore', type=Path, help='Restore a backup.json written by this tool (requires --apply).')
    parser.add_argument('--root', type=Path, default=Path('/'), help='Alternative mounted image root, useful for testing.')
    args = parser.parse_args()
    root = args.root.resolve()
    live = root == Path('/')
    try:
        original = snapshot(root)
        changed = json.loads(args.restore.read_text()) if args.restore else plan(original)
        if set(changed) != set(PATHS):
            raise ValueError('Invalid backup paths.')
        for relative in PATHS:
            if original[relative] == changed[relative]:
                continue
            if 'text' in changed[relative]:
                print(''.join(difflib.unified_diff(original[relative].get('text', '').splitlines(True),
                      changed[relative]['text'].splitlines(True), fromfile=relative, tofile=relative)), end='')
            else:
                print(f'{relative}: {changed[relative]}')
        if not args.apply:
            print('Preview only. Use --apply to install; no services will be restarted.')
            return 0
        if live and os.geteuid() != 0:
            raise PermissionError('Live installation requires administrator access: run with sudo.')
        if live and not args.restore:
            check_live_network_owner()
        if original == changed:
            print('Already configured; nothing changed.')
            return 0
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        backup = root / 'data/artemis/boot-performance/backups' / stamp / 'backup.json'
        backup.parent.mkdir(parents=True, mode=0o700)
        backup.write_text(json.dumps(original, indent=2) + '\n')
        backup.chmod(0o600)
        print(f'Backup: {backup}', flush=True)
        try:
            write_snapshot(root, changed)
            if live:
                subprocess.run(['systemctl', 'daemon-reload'], check=True, timeout=15)
                if not args.restore:
                    effective = subprocess.run(['systemctl', 'show', 'artemis-kiosk.service', '--property=After', '--value'],
                                               check=True, capture_output=True, text=True, timeout=5).stdout.split()
                    if any(unit == 'artemis-jack.service' or unit.startswith('artemis-guitarix@') for unit in effective):
                        raise ValueError('An installed drop-in still orders audio before the kiosk; reverting the change.')
        except Exception:
            write_snapshot(root, original)
            if live:
                subprocess.run(['systemctl', 'daemon-reload'], check=False, timeout=15)
            raise
        print(f'Installed. Backup: {backup}')
        print('Running audio/network services were not restarted. Reboot separately to measure the new boot.')
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
