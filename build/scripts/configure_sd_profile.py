#!/usr/bin/env python3
"""Apply or verify the late, opt-in SD production storage policy."""
import argparse
import os
from pathlib import Path

MASKED_UNITS = (
    'dphys-swapfile.service', 'rpi-swap.service',
    'apt-daily.timer', 'apt-daily.service', 'apt-daily-upgrade.timer',
    'apt-daily-upgrade.service', 'unattended-upgrades.service',
    'man-db.timer', 'fstrim.timer', 'e2scrub_all.timer',
    'rpi-eeprom-update.service', 'rpi-zram-writeback.service',
    'rpi-zram-writeback.timer',
)
RAM_SWAP_PATHS = (
    'etc/systemd/system/swap.target',
    'etc/systemd/system-generators/zram-generator',
)
BOOT_DEBUG_FILES = {
    'usr/local/sbin/artemis-boot-debug': 0o755,
    'etc/systemd/system/artemis-boot-debug.service': 0o644,
}


def configure(root: Path, check: bool = False) -> None:
    generator = root / 'usr/lib/systemd/system-generators/zram-generator'
    if not generator.is_file() or not os.access(generator, os.X_OK):
        raise ValueError('SD profile requires systemd-zram-generator for RAM-only swap')
    data = os.environ.get('ARTEMIS_DATA_ROOT', '/data/artemis')
    user = os.environ.get('ARTEMIS_IMAGE_USER', 'lite')
    if not data.startswith('/data/') or any(c.isspace() for c in data):
        raise ValueError('SD profile requires ARTEMIS_DATA_ROOT beneath /data')
    accounts = [line.split(':') for line in (root / 'etc/passwd').read_text().splitlines()]
    account = next(a for a in accounts if a[0] == user)
    uid, gid = int(account[2]), int(account[3])
    log_path = f'{data}/houston/data/logs'
    fstab = root / 'etc/fstab'
    original = fstab.read_text()
    lines = []
    mounts = set()
    for line in original.splitlines():
        fields = line.split()
        if not fields or fields[0].startswith('#') or len(fields) < 4:
            lines.append(line)
            continue
        source, target, fs, options = fields[:4]
        if fs == 'swap' or target == log_path:
            continue
        mounts.add(target)
        if target == '/data':
            if fs != 'ext4':
                raise ValueError('/data must use ext4')
            line = f'{source} /data ext4 rw,noatime,data=ordered,commit=5,errors=remount-ro 0 2'
        elif target == '/var/log':
            line = 'tmpfs /var/log tmpfs rw,nosuid,nodev,noatime,mode=0755,size=32M 0 0'
        elif source.startswith('/data/'):
            fields[3] = ','.join(o for o in options.split(',') if o != 'nofail')
            line = ' '.join(fields)
        elif target == '/':
            if 'ro' not in options.split(',') or 'rw' in options.split(','):
                raise ValueError('SD profile requires read-only root')
        lines.append(line)
    if not {'/', '/data', '/var/log'} <= mounts:
        raise ValueError('missing required root, data or log mount')
    lines.append(f'tmpfs {log_path} tmpfs rw,nosuid,nodev,noatime,mode=0755,size=32M,uid={uid},gid={gid},x-systemd.requires-mounts-for=/data 0 0')
    expected = '\n'.join(lines) + '\n'
    files = {
        'etc/fstab': expected,
        'etc/artemis/build-profile': 'sd-production\n',
        'etc/systemd/journald.conf.d/90-artemis-sd.conf':
            '[Journal]\nStorage=volatile\nRuntimeMaxUse=16M\nRuntimeKeepFree=16M\n'
            'RateLimitIntervalSec=30s\nRateLimitBurst=1000\nForwardToSyslog=no\n',
        'etc/systemd/coredump.conf.d/90-artemis-sd.conf':
            '[Coredump]\nStorage=none\nProcessSizeMax=0\n',
        # Keep the Pi default size cap, without its automatic SD backing file.
        'etc/systemd/zram-generator.conf.d/90-artemis-sd.conf':
            '[zram0]\nhost-memory-limit=none\nzram-size=min(ram, 2048)\n'
            'fs-type=swap\nswap-priority=100\n',
        'etc/systemd/system/artemis-kiosk.service.d/90-artemis-sd.conf':
            f'[Unit]\nRequiresMountsFor=/data {log_path}\n',
        'etc/systemd/system/rauc.service.d/90-artemis-sd.conf':
            '[Unit]\nRequiresMountsFor=/data\n',
    }
    boot_conf = (root / 'etc/artemis/boot-ab.conf').read_text()
    if 'BOOTFS_MOUNT_OPTIONS=ro,noatime\n' not in boot_conf:
        raise ValueError('SD profile requires read-only A/B boot mounts')
    for name, content in files.items():
        path = root / name
        if check:
            if not path.exists() or path.read_text() != content:
                raise ValueError(f'SD profile policy mismatch: {name}')
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            path.chmod(0o644)
    masks = [f'etc/systemd/system/{unit}' for unit in MASKED_UNITS]
    # The Pi generator defaults to zram+file; use the static RAM-only policy
    # above instead. Leave the generic zram generator and swap target enabled.
    masks += ['etc/systemd/system-generators/rpi-swap-generator']
    for unit in masks:
        path = root / unit
        if check:
            if not path.is_symlink() or os.readlink(path) != '/dev/null':
                raise ValueError(f'SD profile requires masked {unit}')
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            path.symlink_to('/dev/null')
    for name in RAM_SWAP_PATHS:
        path = root / name
        if path.is_symlink() and os.readlink(path) == '/dev/null':
            if check:
                raise ValueError(f'SD profile requires unmasked {name}')
            # Migrate the masks applied by the original SD profile.
            path.unlink()
    payload = Path(__file__).resolve().parents[1] / 'rootfs'
    for name, mode in BOOT_DEBUG_FILES.items():
        path = root / name
        content = (payload / name).read_bytes()
        if check:
            if (not path.is_file() or path.read_bytes() != content
                    or path.stat().st_mode & 0o777 != mode):
                raise ValueError(f'SD profile boot diagnostics mismatch: {name}')
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            path.chmod(mode)
    # Start as soon as /data is available, even if a later mount prevents
    # multi-user.target (and the normal boot-health service) from starting.
    link = root / 'etc/systemd/system/data.mount.wants/artemis-boot-debug.service'
    target = '../artemis-boot-debug.service'
    if check:
        if not link.is_symlink() or os.readlink(link) != target:
            raise ValueError('SD profile boot diagnostics must start with data.mount')
    else:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(target)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if os.environ.get('ARTEMIS_BUILD_PROFILE', 'default') == 'sd-production':
        configure(args.root, args.check)


if __name__ == '__main__':
    main()
