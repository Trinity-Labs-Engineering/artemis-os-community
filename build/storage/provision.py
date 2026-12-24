#!/usr/bin/python3 -BS
"""Finish a verified factory installation, before USB and kiosk startup."""
import fcntl
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import time

from storage import (DATA, PROOF, STATE, allocation, boot_disk, check_data, ext_size, factory_plan,
                     log, output, proof, protected, read_state, require, sysnum)

USB = DATA / 'artemis/usb'
LOCAL = DATA / 'artemis/user-files'
FINAL = USB / 'transfer.img'
STAGE = USB / '.factory.tmp'
DIRS = ('Downloads', 'Recordings', 'Imports/NAM', 'Imports/IR', 'Imports/Samples', 'Updates')
LOCK = Path('/run/lock/artemis-usb-transfer.lock')
GADGETS = Path('/sys/kernel/config/usb_gadget')


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(state, phase, **fields):
    state.update(fields, phase=phase)
    directory = DATA / STATE
    temp = directory / '.next'
    temp.unlink(missing_ok=True)
    with temp.open('x') as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(state, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, directory / 'state.json')
    sync_dir(directory)
    log('saved', phase, 'USB bytes', state['target'], state['reason'])


def available():
    stats = os.statvfs(DATA)
    return stats.f_bavail * stats.f_frsize


def free_loop(path):
    for _ in range(50):
        if not output('losetup', '-j', path):
            return
        time.sleep(0.1)
    raise ValueError(f'loop owner on {path}')


def check_owner():
    require(not LOCAL.is_mount() and not any(LOCAL.iterdir()), 'user-files is mounted or populated')
    if GADGETS.exists():
        for gadget in GADGETS.iterdir():
            require(not (gadget / 'UDC').read_text().strip()
                    and not any(gadget.glob('functions/mass_storage.*')), 'active or incomplete USB gadget')
    require(set(USB.iterdir()) <= {STAGE, FINAL}, 'unexpected USB directory contents')
    for path in USB.iterdir():
        protected(path, stat.S_IFREG | 0o600, DATA.stat().st_dev)
        free_loop(path)


def identity(path, state, links=1):
    st = protected(path, stat.S_IFREG | 0o600, DATA.stat().st_dev)
    require(st.st_ino == state['inode'] and st.st_nlink == links, f'unfamiliar file: {path}')
    return st


def volume(path, state):
    st = identity(path, state)
    require(st.st_size == state['target'] and st.st_blocks * 512 >= st.st_size, 'wrong or sparse backing file')
    with path.open('rb') as f:
        boot = f.read(512)
    # exFAT VolumeLength, VolumeSerialNumber and BytesPerSectorShift.
    require(boot[3:11] == b'EXFAT   ' and 9 <= boot[108] <= 12
            and struct.unpack_from('<Q', boot, 72)[0] << boot[108] == st.st_size,
            'wrong exFAT capacity')
    serial = boot[100:104].hex()
    require(not state['serial'] or serial == state['serial'], 'exFAT serial changed')
    return serial


def verify_offline(path, state):
    free_loop(path)
    subprocess.run(['fsck.exfat', '-n', path], check=True)
    require(output('blkid', '-p', '-s', 'LABEL', '-o', 'value', path) == 'ARTEMIS', 'wrong volume label')
    serial = volume(path, state)
    require(available() >= state['policy']['reserve'], 'protected reserve exhausted')
    return serial


def initialize_directories():
    # Keep the new filesystem private until publication. mount -o loop uses
    # autoclear, and verify_offline waits for the detach before inspecting it.
    path = DATA / STATE / 'volume'
    path.mkdir(mode=0o700, exist_ok=True)
    protected(path, stat.S_IFDIR | 0o700, DATA.stat().st_dev)
    require(not any(path.iterdir()), 'nonempty private mount point')
    subprocess.run(['mount', '-t', 'exfat', '-o', 'loop,rw,nosuid,nodev,noexec', STAGE, path], check=True)
    try:
        source = output('findmnt', '-n', '-o', 'SOURCE', '--mountpoint', path)
        require(output('losetup', '-n', '-O', 'BACK-FILE', source) == str(STAGE), 'wrong staging mount')
        for name in DIRS:
            (path / name).mkdir(parents=True)
            require((path / name).is_dir(), f'cannot initialize {name}')
        subprocess.run(['sync', '-f', path], check=True)
    finally:
        subprocess.run(['umount', path], check=True)
    path.rmdir()


def stage(state, size):
    policy = state['policy']
    if STAGE.exists():
        require(state['phase'] == 'allocating', 'unexpected staging file')
        identity(STAGE, state)
        STAGE.unlink()
        sync_dir(USB)
    requested, feasible = allocation(policy['original'], policy['base'], policy['percent'],
                                     size, available(), policy['reserve'])
    target = state['target'] or feasible
    require(policy['base'] <= target <= feasible, 'saved allocation no longer fits')
    reason = 'capped to preserve internal reserve' if target < requested else ''
    log('USB requested/target', requested, target, 'gross internal', size - target, reason)
    # Persist the inode before making it visible. An interruption before
    # linkat leaves only an anonymous inode, reclaimed by ext4.
    fd = os.open(USB, os.O_TMPFILE | os.O_RDWR, 0o600)
    try:
        save(state, 'allocating', target=target, inode=os.fstat(fd).st_ino, reason=reason, serial='')
        directory = os.open(USB, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.link(f'/proc/self/fd/{fd}', STAGE.name, dst_dir_fd=directory, follow_symlinks=True)
        finally:
            os.close(directory)
        sync_dir(USB)
        os.posix_fallocate(fd, 0, target)
        os.fsync(fd)
        identity(STAGE, state)
        subprocess.run(['mkfs.exfat', '-L', 'ARTEMIS', STAGE], check=True)
        initialize_directories()
        os.fsync(fd)
    finally:
        os.close(fd)
    save(state, 'verified', serial=verify_offline(STAGE, state))


def publish(state):
    require(state['phase'] == 'verified', 'unverified publication')
    if not FINAL.exists():
        verify_offline(STAGE, state)
        os.link(STAGE, FINAL)  # Atomic, same filesystem, cannot clobber.
        sync_dir(USB)
    if STAGE.exists():
        identity(FINAL, state, links=2)
        identity(STAGE, state, links=2)
        STAGE.unlink()
        sync_dir(USB)
    verify_offline(FINAL, state)
    save(state, 'complete')


def provision(state, size):
    policy = state['policy']
    if not policy['base']:
        require(state['phase'] in ('pending', 'complete'), 'unexpected USB state')
        if state['phase'] == 'pending':
            save(state, 'complete')
        return
    dev = DATA.stat().st_dev
    protected(USB.parent, stat.S_IFDIR | 0o1775, dev)
    protected(USB, stat.S_IFDIR | 0o700, dev)
    protected(LOCAL, stat.S_IFDIR | 0o755, dev)
    check_owner()
    if state['phase'] == 'complete':
        require(state['serial'] and not STAGE.exists(), 'inconsistent completed volume')
        volume(FINAL, state)
        return
    if state['phase'] == 'verified':
        requested, _ = allocation(policy['original'], policy['base'], policy['percent'],
                                  size, size, policy['reserve'])
        require(state['target'] <= requested, 'invalid verified allocation')
    else:
        require(not FINAL.exists(), 'refusing existing transfer.img')
        stage(state, size)
    publish(state)


def retire_receiver(data):
    # The settings parent is player-writable. Never follow a redirected path.
    parent = os.open(data, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in ('artemis', 'btmidi'):
            child = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        os.unlink('enabled', dir_fd=parent)
        os.fsync(parent)
    except FileNotFoundError:
        pass
    except OSError as exc:
        log('ignored unsafe or inaccessible legacy opt-in', str(exc))
    finally:
        os.close(parent)


def run():
    disk, node = boot_disk()
    require(DATA.is_mount() and DATA.stat().st_dev == node.stat().st_rdev
            and output('findmnt', '-no', 'FSROOT', '--mountpoint', DATA) == '/', 'incorrect /data mount')
    require(not os.statvfs(DATA).f_flag & os.ST_RDONLY, 'read-only data')
    retire_receiver(DATA)
    state = read_state(DATA)
    if not state:
        return
    check_data(node, state['policy']['uuid'])
    size = sysnum(node, 'size') * 512
    if state['phase'] != 'complete':
        require(PROOF.read_text() == proof(node, state['policy'], size) and size == ext_size(node),
                'missing initramfs verification')
        # The fast path proves size without inspecting the other slot.
        # Check the full factory layout before starting or resuming allocation.
        _, _, target, writes = factory_plan(disk, node, state['policy'])
        require(not writes and target == size, 'incomplete factory growth')
    LOCK.parent.mkdir(exist_ok=True)
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        provision(state, size)
        if state['policy']['base']:
            Path('/run/artemis-storage-usb').touch()


if __name__ == '__main__':
    run()
