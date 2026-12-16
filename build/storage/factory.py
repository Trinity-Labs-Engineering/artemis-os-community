"""Host only. No code on the target can create a pending record."""
import json
import os
from pathlib import Path
import sys
import time

import storage as s


def factory(disk, data):
    total = s.capacity(disk)
    with disk.open('rb', buffering=0) as f:
        sectors, parts = s.table(f.fileno())
        nodes = s.verify_nodes(disk, parts)
        s.require(data.is_mount() and nodes[7].stat().st_rdev == data.stat().st_dev, 'wrong p7 mount')
        original = parts[6][1] * s.SECTOR
        s.require(sum(parts[6]) == total and s.ext_size(nodes[7]) == original, 'unexpected p7 geometry')
        usb = os.environ['ARTEMIS_USB_TRANSFER_SIZE']
        base = int(s.output('numfmt', '--from=iec', usb)) if usb else 0
        percent = int(os.environ['ARTEMIS_USB_GROWTH_PERCENT'])
        reserve = int(os.environ.get('ARTEMIS_USB_TRANSFER_RESERVE_BYTES', '536870912'))
        s.allocation(original, base, percent, original, original, reserve)
        policy = dict(version=1, original=original, base=base, percent=percent, reserve=reserve,
                      layout=s.signature(sectors), uuid=s.filesystem(nodes[7])['UUID'],
                      root5=s.filesystem(nodes[5])['UUID'], root6=s.filesystem(nodes[6])['UUID'])
        s.check_data(nodes[7], policy['uuid'])
        _, _, writes = s.plan(f.fileno(), policy, total)
        s.require(not writes, 'incomplete factory layout')
        return dict(policy=policy, phase='pending', target=0, inode=0, serial='', reason='')


def main(command, root, disk):
    data = root / 'data'
    directory = data / s.STATE
    s.POLICY = root / 'etc/artemis/storage.json'
    expected = factory(disk, data)
    if command == 'create':
        directory.mkdir(mode=0o700)
        s.POLICY.parent.mkdir(exist_ok=True, parents=True)
        s.POLICY.write_text(json.dumps(expected['policy']))
        # Capture the trusted builder time after mounting the factory data
        # partition. Keep it outside the persistent v1 policy and state.
        s.POLICY.with_name('storage-epoch').write_text(f'{int(time.time())}\n')
        with (directory / 'state.json').open('x') as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(expected, out)
    _, mounted, _, _ = s.ext_info(s.partitions(disk)[7])
    s.require(s.build_epoch() >= mounted, 'storage build time predates factory mount')
    s.require(s.read_state(data) == expected, 'wrong pending record')
    if command == 'validate' and expected['policy']['base']:
        for name, mode in [('artemis', 0o1775), ('artemis/usb', 0o700), ('artemis/user-files', 0o755)]:
            s.protected(data / name, s.stat.S_IFDIR | mode, data.stat().st_dev)
            if '/' in name:
                s.require(not any((data / name).iterdir()), f'unexpected seed contents in {name}')
    s.log('verified factory policy, USB growth percent', expected['policy']['percent'])


if __name__ == '__main__':
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
