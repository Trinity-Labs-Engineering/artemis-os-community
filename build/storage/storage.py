"""Factory policy, DOS geometry and the initramfs phase of Artemis storage setup."""
import fcntl
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import time

MIB = 1 << 20
SECTOR = 512
MAX = (1 << 63) - 1
POLICY = Path('/etc/artemis/storage.json')
PROOF = Path('/run/artemis-storage-verified')
SYS = Path('/sys/class/block')
STATE = '.artemis-storage'
DATA = Path('/data')
trace = None


def require(condition, message):
    if not condition:
        raise ValueError(message)


def log(*args):
    print('artemis-storage:', *args, flush=True)
    if trace is not None:
        print(*args, file=trace, flush=True)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def allocation(original, base, percent, final, available, reserve):
    """Return requested and feasible backing bytes. Zero base disables USB."""
    for n in (original, base, percent, final, available, reserve):
        require(type(n) is int and 0 <= n <= MAX, 'invalid byte count or percentage')
    require(0 < original <= final and percent <= 100, 'undersized data or invalid percentage')
    if not base:
        return 0, 0
    requested = base + (final - original) // MIB * percent // 100 * MIB
    require(requested <= MAX and available >= base + reserve, 'USB base and reserve cannot fit')
    cap = (available - reserve) // MIB * MIB
    return requested, requested if requested <= available - reserve else max(base, cap)


def protected(path, mode, device):
    st = path.lstat()
    require(st.st_mode == mode and st.st_uid == 0 and st.st_dev == device
            and (mode == stat.S_IFDIR | 0o1775 or st.st_gid == 0),
            f'unsafe path, mode or owner: {path}')
    return st


def read_json(path):
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), 'duplicate storage field')
        return dict(pairs)
    require(path.stat().st_size <= 8192, 'oversize storage record')
    return json.loads(path.read_text(), object_pairs_hook=unique)


def read_state(data):
    directory = data / STATE
    try:
        directory.lstat()
    except FileNotFoundError:
        log('no factory record, leaving legacy storage unchanged')
        return None
    dev = data.stat().st_dev
    protected(directory, stat.S_IFDIR | 0o700, dev)
    require({item.name for item in directory.iterdir()} <= {'state.json', '.next'}, 'unknown factory files')
    if (directory / '.next').exists():
        protected(directory / '.next', stat.S_IFREG | 0o600, dev)
    path = directory / 'state.json'
    protected(path, stat.S_IFREG | 0o600, dev)
    state = read_json(path)
    require(set(state) == {'policy', 'phase', 'target', 'inode', 'serial', 'reason'}
            and state['phase'] in ('pending', 'allocating', 'verified', 'complete')
            and all(type(state[k]) is int and 0 <= state[k] <= MAX for k in ('target', 'inode'))
            and all(type(state[k]) is str for k in ('reason', 'serial')), 'bad storage state')
    policy = state['policy']
    require(set(policy) == {'version', 'base', 'percent', 'reserve', 'original', 'uuid', 'root5', 'root6', 'layout'}
            and type(policy['version']) is int and policy['version'] == 1
            and all(type(policy[k]) is str and policy[k] for k in ('uuid', 'root5', 'root6'))
            and type(policy['layout']) is list and len(policy['layout']) == 4,
            'invalid storage policy')
    allocation(policy['original'], policy['base'], policy['percent'], policy['original'],
               policy['original'], policy['reserve'])
    require(not state['serial'] or (len(state['serial']) == 8 and
            all(c in '0123456789abcdef' for c in state['serial'])), 'invalid serial')
    log('phase', state['phase'])
    if state['phase'] == 'complete':
        if policy['base']:
            require(state['target'] >= policy['base'] and state['inode'] and len(state['serial']) == 8,
                    'missing completed volume identity')
        else:
            require(not (state['target'] or state['inode'] or state['serial']), 'unexpected USB identity')
        log('already provisioned, skipping sizing')
    else:
        require(json.dumps(policy, sort_keys=True) == json.dumps(read_json(POLICY), sort_keys=True),
                'factory policy mismatch')
        if state['phase'] == 'pending':
            require(not any(state[k] for k in ('target', 'inode', 'serial', 'reason')), 'dirty pending state')
        else:
            require(policy['base'] and state['target'] >= policy['base'] and state['inode']
                    and bool(state['serial']) == (state['phase'] == 'verified'), 'invalid staging state')
    return state


def partitions(disk):
    return {int(p.read_text()): Path('/dev') / p.parent.name
            for p in (SYS / disk.name).glob('*/partition')}


def sysnum(node, field):
    return int((SYS / node.name / field).read_text())


def capacity(disk):
    require(sysnum(disk, 'queue/logical_block_size') == SECTOR, 'unsupported logical sector size')
    total = sysnum(disk, 'size')
    require(0 < total < 1 << 32, 'unsupported MBR capacity')
    return total


def filesystem(device):
    fields = dict(line.split('=', 1) for line in output('blkid', '-p', '-o', 'export', device).splitlines())
    require(fields['TYPE'] == 'ext4', f'expected ext4 on {device}')
    return fields


def boot_disk():
    args = Path('/proc/cmdline').read_text().split()
    root, = [a.split('=', 1)[1] for a in args if a.startswith('root=')]
    slot, = [a.split('=', 1)[1] for a in args if a.startswith('rauc.slot=')]
    number = {'rootfs.0': 5, 'rootfs.1': 6}[slot]
    log('slot', slot)
    require(root.startswith('PARTUUID=') and root.endswith(f'-0{number}'), 'wrong boot slot')
    nodes = output('blkid', '-c', '/dev/null', '-t', root, '-o', 'device').splitlines()
    require(len(nodes) == 1, 'ambiguous boot disk')
    node = Path(nodes[0])
    disk = Path('/dev') / (SYS / node.name).resolve(strict=True).parent.name
    parts = partitions(disk)
    require(parts[number] == node and parts[7].is_block_device(), 'missing data partition')
    labels = output('blkid', '-c', '/dev/null', '-t', 'LABEL=ARTEMIS-DATA', '-o', 'device').splitlines()
    require(labels == [str(parts[7])], 'missing or ambiguous ARTEMIS-DATA')
    return disk, parts[7]


# The DOS EBR for p6 describes the extent containing the last EBR and p7.
# These are the only three little-endian lengths permitted to change.
LENGTHS = ((0, 506), (2, 474), (3, 458))


def table(fd):
    sectors = []

    def read(lba):
        sector = os.pread(fd, SECTOR, lba * SECTOR)
        require(sector[510:] == b'\x55\xaa', f'invalid DOS sector {lba}')
        sectors.append((lba, sector))
        return [struct.unpack_from('<4xB3xII', sector, 446 + 16 * i) for i in range(4)]

    primary = read(0)
    require([entry[0] for entry in primary[:3]] == [12] * 3 and primary[3][0] in (5, 15),
            'unexpected primary partition types')
    parts = [entry[1:] for entry in primary]
    end = 1
    for start, count in parts:
        require(start >= end and count, 'overlapping or empty primary partition')
        end = start + count
    extended = parts[3][0]
    lba = extended
    bound = end
    for index in (5, 6, 7):
        (kind, offset, count), link, unused1, unused2 = read(lba)
        require(kind == 131 and offset and count and unused1 == unused2 == (0, 0, 0)
                and lba + offset + count <= bound, 'invalid logical partition')
        parts.append((lba + offset, count))
        if index == 7:
            require(link == (0, 0, 0), 'unexpected trailing partition')
        else:
            kind, relative, size = link
            next_lba = extended + relative
            bound = next_lba + size
            require(kind in (5, 15) and next_lba >= lba + offset + count and bound <= end,
                    'bad EBR containment')
            lba = next_lba
    return sectors, parts


def signature(sectors):
    # Compare every byte, including disk signature, EBR locations and unused
    # entries, except for the three checked length fields.
    normalized = [bytearray(b) for _, b in sectors]
    for index, offset in LENGTHS:
        struct.pack_into('<I', normalized[index], offset, 0)
    return [[lba, b.hex()] for (lba, _), b in zip(sectors, normalized)]


def aligned_end(total):
    return total // (MIB // SECTOR) * (MIB // SECTOR)


def plan(fd, policy, total):
    sectors, parts = table(fd)
    require(signature(sectors) == policy['layout'], 'foreign partition table')
    start = parts[6][0]
    original_end = start + policy['original'] // SECTOR
    end = aligned_end(total)
    require(original_end <= end < 1 << 32, 'undersized or unsupported device')
    writes = []
    for (index, offset), origin in zip(LENGTHS, (parts[3][0], sectors[3][0], start)):
        lba, raw = sectors[index]
        current = origin + struct.unpack_from('<I', raw, offset)[0]
        require(current in (original_end, end), 'unexpected intermediate partition length')
        if current != end:
            new = bytearray(raw)
            struct.pack_into('<I', new, offset, end - origin)
            writes.append((lba, new))
    return parts, (end - start) * SECTOR, writes


def edit(fd, policy, total):
    for _ in LENGTHS:
        _, _, writes = plan(fd, policy, total)
        if not writes:
            return
        lba, new = writes[0]
        log('extending DOS extent at sector', lba)
        require(os.pwrite(fd, new, lba * SECTOR) == SECTOR, 'short partition write')
        os.fsync(fd)
        require(os.pread(fd, SECTOR, lba * SECTOR) == new, 'partition readback failed')


def idle(disk):
    nodes = [disk, *partitions(disk).values()]
    mounted = {line.split()[2] for line in Path('/proc/self/mountinfo').read_text().splitlines()}
    for node in nodes:
        path = SYS / node.name
        require(not any((path / 'holders').iterdir()) and (path / 'dev').read_text().strip() not in mounted,
                f'mounted or held: {node}')


def verify_nodes(disk, parts):
    nodes = partitions(disk)
    require(set(nodes) == set(range(1, 8)), 'unexpected kernel partition list')
    for n, (start, count) in enumerate(parts, 1):
        node = nodes[n]
        # Linux exposes only a small placeholder block device for p4.
        major, minor = map(int, (SYS / node.name / 'dev').read_text().split(':'))
        require(node.is_block_device() and node.stat().st_rdev == os.makedev(major, minor)
                and sysnum(node, 'start') == start
                and (n == 4 or sysnum(node, 'size') == count), f'stale kernel geometry: {node}')
    return nodes


def ext_info(node):
    with node.open('rb', buffering=0) as f:
        sb = os.pread(f.fileno(), 1024, 1024)
    require(sb[56:58] == b'\x53\xef', 'missing ext4 superblock')
    blocks = struct.unpack_from('<I', sb, 4)[0]
    shift = struct.unpack_from('<I', sb, 24)[0]
    require(shift <= 6 and not any(sb[336:340]), 'unsupported ext4 block count or size')
    # ext4 s_mtime, s_wtime and s_lastcheck as compared by e2fsprogs.
    mounted, written, checked = struct.unpack_from('<II12xI', sb, 44)
    return blocks * (1024 << shift), mounted, written, checked


def ext_size(node):
    return ext_info(node)[0]


def report_ext(node):
    info = ext_info(node)
    log('ext4 bytes/mount/write/check', *info)
    return info


def build_epoch():
    stamp = POLICY.with_name('storage-epoch').read_text().strip()
    require(len(stamp) == 10 and stamp.isascii() and stamp.isdecimal()
            and 1577836800 <= int(stamp) < 1 << 32, 'invalid storage build time')
    return int(stamp)


def tool_environment():
    # A clock before 2010 makes e2fsck 1.47.2 leave s_lastcheck stale
    # even after a successful forced check. libext2fs has its own clock.
    floor = build_epoch()
    now = int(time.time())
    env = os.environ.copy()
    for key in ('SOURCE_DATE_EPOCH', 'E2FSCK_TIME', 'E2FSPROGS_FAKE_TIME'):
        env.pop(key, None)
    if now < floor:
        env.update(E2FSCK_TIME=str(floor), E2FSPROGS_FAKE_TIME=str(floor))
    log('clock/build', now, floor, 'using', 'build' if now < floor else 'system')
    return env


def run_tool(name, node, env):
    args = [name, '-fp', node] if name == 'e2fsck' else [name, node]
    log('stage', name)
    rc = subprocess.run(args, env=env).returncode
    log(name, 'exit', rc)
    info = report_ext(node)
    require(rc == 0 or (name == 'e2fsck' and rc == 1), f'{name} failed with status {rc}')
    return info


def check_data(node, uuid):
    fields = filesystem(node)
    require(fields['LABEL'] == 'ARTEMIS-DATA' and fields['UUID'] == uuid, 'data identity changed')


def probe(node):
    path = Path('/run/artemis-storage-probe')
    path.mkdir(mode=0o700, exist_ok=True)
    subprocess.run(['mount', '-t', 'ext4', '-o', 'ro,nosuid,nodev,noexec', node, path], check=True)
    try:
        require(path.stat().st_dev == node.stat().st_rdev, 'probe mounted wrong device')
        return read_state(path)
    finally:
        subprocess.run(['umount', path], check=True)


def factory_plan(disk, node, policy):
    log('stage geometry and identity')
    total = capacity(disk)
    with disk.open('rb', buffering=0) as f:
        parts, target, writes = plan(f.fileno(), policy, total)
    log('capacity', total * SECTOR, 'p7 baseline/current/target', policy['original'], parts[6][1] * SECTOR, target)
    nodes = verify_nodes(disk, parts)
    require(nodes[7] == node, 'data partition changed')
    for n in (5, 6):
        require(filesystem(nodes[n])['UUID'] == policy[f'root{n}'], 'root identity changed')
    check_data(node, policy['uuid'])
    return total, parts, target, writes


def grow(disk, node, policy):
    total, parts, target, writes = factory_plan(disk, node, policy)
    require(policy['original'] <= report_ext(node)[0] <= parts[6][1] * SECTOR, 'unexpected ext4 size')
    # A read-only mount can still clean up orphans. Recover offline before
    # the first mount, then require the recovered record to authorize growth.
    idle(disk)
    log('stage build clock')
    env = tool_environment()
    size, mounted, _, checked = run_tool('e2fsck', node, env)
    require(policy['original'] <= size <= parts[6][1] * SECTOR, 'unexpected recovered ext4 size')
    check_data(node, policy['uuid'])
    log('stage eligibility after journal replay')
    current = probe(node)
    if not current or current['phase'] == 'complete':
        return
    require(current['policy'] == policy, 'factory policy changed after journal replay')
    # Do not lengthen the partition if resize2fs would reject this check.
    if size < target:
        log('stage last check vs last mount')
        require(checked >= mounted, 'ext4 check predates last mount')
    require(not writes or current['phase'] == 'pending', 'unexpected resize after allocation')
    idle(disk)
    if writes:
        log('stage partition growth')
        # Exclusive whole-disk open also rejects swap and mounts in other namespaces.
        fd = os.open(disk, os.O_RDWR | os.O_EXCL)
        try:
            edit(fd, policy, total)
            log('stage partition reread')
            fcntl.ioctl(fd, 0x125f)  # BLKRRPART
            parts, _, remaining = plan(fd, policy, total)
            require(not remaining, 'incomplete DOS update')
        finally:
            os.close(fd)
        subprocess.run(['udevadm', 'settle', '--timeout=15'], check=True)
        for attempt in range(30):
            try:
                require(verify_nodes(disk, parts)[7] == node, 'data node changed')
                check_data(node, policy['uuid'])
                break
            except (OSError, ValueError, subprocess.CalledProcessError):
                if attempt == 29:
                    raise
                time.sleep(0.1)
    idle(disk)
    check_data(node, policy['uuid'])
    if ext_size(node) < target:
        run_tool('resize2fs', node, env)
    log('stage final size and identity')
    check_data(node, policy['uuid'])
    require(ext_size(node) == target, 'ext4 did not reach target')
    log('verified ext4 bytes', target)
    PROOF.write_text(proof(node, policy, target))


def proof(node, policy, size):
    return json.dumps([node.stat().st_rdev, policy, size], sort_keys=True)


def early():
    log('stage boot disk', 'clock', int(time.time()), 'uptime', round(time.monotonic(), 2))
    disk, node = boot_disk()
    # Only the original factory image can authorize sizing. Legacy and
    # updated installations use the normal /data check and mounted service.
    policy = read_json(POLICY)
    if filesystem(node)['UUID'] != policy['uuid']:
        log('different factory data UUID, deferring to /data without growth proof')
        return
    # Leave a fully sized filesystem to the normal /data fsck. The size
    # proof also lets USB provisioning resume after a cut following resize2fs.
    sectors = sysnum(node, 'size')
    size = sectors * SECTOR
    if ext_size(node) == size:
        if sysnum(node, 'start') + sectors == aligned_end(capacity(disk)):
            log('already sized, deferring recovery and state to /data')
            PROOF.write_text(proof(node, policy, size))
            return
        if size != policy['original']:
            # For example, a provisioned image copied to larger media.
            log('non-factory size, deferring to /data without growth proof')
            return
    grow(disk, node, policy)


if __name__ == '__main__':
    # Only structured metadata goes to the display and optional diagnostic
    # medium. Keep subprocess output, paths and tracebacks in the RAM log.
    with open('/run/artemis-storage.trace', 'w') as trace:
        try:
            early()
        except Exception as exc:
            log('failed', type(exc).__name__, 'uptime', round(time.monotonic(), 2))
            raise
        log('storage checks passed')
