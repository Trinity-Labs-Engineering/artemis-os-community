"""Private subprocess fixture for test_image_partitions. Only use fresh loop files."""
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'storage'))
import factory
import storage as s


def run(*args):
    subprocess.run(args, check=True)


def attach(image):
    device = Path(s.output('losetup', '--find', '--show', '--partscan', image))
    assert device.name.startswith('loop')
    assert s.output('losetup', '-n', '-O', 'BACK-FILE', device) == str(image)
    run('udevadm', 'settle')
    return device


def contents(disk):
    return {i: (s.output('blkid', '-s', 'PARTUUID', '-o', 'value', path),
                s.output('sha256sum', path).split()[0] if i in (1, 2, 3, 5, 6) else '')
            for i, path in s.partitions(disk).items()}


def exercise(work):
    image = work / 'fixture.img'
    data = work / 'data'
    data.mkdir()
    with image.open('xb') as f:
        f.truncate(512*s.MIB)
    run('parted', '-s', image, 'mklabel', 'msdos')
    for start, end in [(1, 33), (33, 65), (65, 97)]:
        run('parted', '-s', image, 'mkpart', 'primary', 'fat32', f'{start}MiB', f'{end}MiB')
    run('parted', '-s', image, 'mkpart', 'extended', '97MiB', '100%')
    for start, end in [(98, 272), (273, 447), (448, 512)]:
        run('parted', '-s', image, 'mkpart', 'logical', 'ext4', f'{start}MiB', '100%' if end == 512 else f'{end}MiB')
    disk = attach(image)
    try:
        nodes = s.partitions(disk)
        for i in (5, 6, 7):
            run('mkfs.ext4', '-qF', '-L', {5:'ARTEMIS-ROOT-A', 6:'ARTEMIS-ROOT-B', 7:'ARTEMIS-DATA'}[i], nodes[i])
        run('mount', nodes[7], data)
        os.environ.update(ARTEMIS_USB_TRANSFER_SIZE='16M', ARTEMIS_USB_GROWTH_PERCENT='35',
                          ARTEMIS_USB_TRANSFER_RESERVE_BYTES=str(s.MIB))
        factory.main('create', work, disk)
        (data / 'artemis/usb').mkdir(parents=True, mode=0o700)
        (data / 'artemis/user-files').mkdir()
        (data / 'artemis').chmod(0o1775)
        factory.main('validate', work, disk)
        unexpected = data / 'artemis/usb/transfer.img'
        unexpected.touch()
        try:
            factory.main('validate', work, disk)
        except ValueError:
            pass
        else:
            raise AssertionError('unexpected seed accepted')
        unexpected.unlink()
        policy = s.read_state(data)['policy']
        assert policy['percent'] == 35
        (data / 'sentinel').write_bytes(b'protected')
        run('umount', data)
        before = contents(disk)
        with disk.open('rb') as f:
            original = s.table(f.fileno())[1]
    finally:
        if data.is_mount():
            run('umount', data)
        run('losetup', '-d', disk)

    with image.open('r+b') as f:
        f.truncate(768*s.MIB+512)
    disk = attach(image)
    try:
        node = s.partitions(disk)[7]
        s.PROOF = work / 'verified'
        with patch.object(s, 'boot_disk', return_value=(disk, node)):
            # Stop after each single durable write, then resume from disk.
            for expected in range(3, 3 - int(sys.argv[2]), -1):
                with disk.open('rb') as f:
                    assert len(s.plan(f.fileno(), policy, s.capacity(disk))[2]) == expected
                write = os.pwrite
                def interrupt(*args):
                    write(*args)
                    os.fsync(args[0])
                    raise InterruptedError
                with patch.object(os, 'pwrite', side_effect=interrupt):
                    try:
                        s.early()
                    except InterruptedError:
                        pass
                    else:
                        raise AssertionError('no partition edit')
                run('blockdev', '--rereadpt', disk)
                run('udevadm', 'settle')
            s.early()
            # A fresh boot loses /run even if the USB transaction is pending.
            assert s.PROOF.read_text() == s.proof(node, policy, 320*s.MIB)
            s.PROOF.unlink()
            with patch.object(s, 'grow', side_effect=AssertionError):
                s.early()
        assert contents(disk) == before
        with disk.open('rb') as f:
            after = s.table(f.fileno())[1]
        assert [p[0] for p in after] == [p[0] for p in original]
        assert sum(after[3]) == sum(after[6]) == 768*2048
        assert s.ext_size(node) == 320*s.MIB
        assert s.PROOF.read_text() == s.proof(node, policy, 320*s.MIB)
        s.check_data(node, policy['uuid'])
        run('mount', node, data)
        assert (data/'sentinel').read_bytes() == b'protected'
        # The mounted service rechecks the DOS chain and slot identities.
        _, _, target, writes = s.factory_plan(disk, node, policy)
        assert not writes and target == 320*s.MIB
    finally:
        if data.is_mount():
            run('umount', data)
        run('losetup', '-d', disk)


if __name__ == '__main__':
    exercise(Path(sys.argv[1]).resolve())
