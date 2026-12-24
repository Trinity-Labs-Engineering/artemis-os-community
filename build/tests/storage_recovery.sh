#!/usr/bin/env bash
# No root or block devices. Optionally test an extracted ARM64 initramfs.
set -euo pipefail
export LC_ALL=C
src=$(realpath "$(dirname "$0")/../storage")
checker=(e2fsck)
if [[ $# -gt 0 ]]; then
    rd=$(realpath "$1")
    src=$rd/usr/local/lib/artemis
    lib=$rd/usr/lib/aarch64-linux-gnu
    checker=("$lib/ld-linux-aarch64.so.1" --library-path "$lib" "$rd/usr/sbin/e2fsck")
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
truncate -s 128M data
mkfs.ext4 -q -b 4096 -L ARTEMIS-DATA -O orphan_file,metadata_csum data
block=$(debugfs -R 'bmap <12> 0' data)
[[ $block =~ ^[1-9][0-9]*$ ]]
read_block() {
    dd if=data bs=4096 skip="$block" count=1 status=none
}
# Commit a good orphan-file block, then leave its home copy inconsistent.
read_block > good
debugfs -w -f - data <<END
journal_open -c -v 3
journal_write -b $block good
journal_close
feature orphan_present
END
printf '\017' | dd of=data bs=1 seek=$((4096*block)) conv=notrunc status=none
if read_block | cmp -s good -; then exit 1; fi
debugfs -R "logdump -b $block" data | grep -F "FS block $block logged"
dumpe2fs -h data | grep -E '^Filesystem features:.*needs_recovery.*orphan_present'

# Substitute the boot device and sysfs geometry only. No mounts or growth
# tools may run, even when the factory UUID matches this dirty filesystem.
python3 -BS - "$src" <<'PY'
from pathlib import Path
import json, sys
sys.path.insert(0, sys.argv[1])
import storage as s
node = Path('data')
size = node.stat().st_size
policy = dict(uuid=s.filesystem(node)['UUID'], original=size // 2)
s.POLICY = Path('storage.json')
s.POLICY.write_text(json.dumps(policy))
s.PROOF = Path('proof')
s.boot_disk = lambda: ('disk', node)
s.sysnum = lambda dev, key: {
    ('disk', 'queue/logical_block_size'): 512, ('disk', 'size'): 2048 + size // 512,
    (node, 'start'): 2048, (node, 'size'): size // 512,
}[dev, key]
def forbidden(*args, **kwargs):
    raise AssertionError('unexpected early mount or growth')
s.probe = s.grow = forbidden
s.early()
assert s.PROOF.read_text() == s.proof(node, policy, size)
PY

# Model the normal pre-mount check. Require automatic repair to suffice.
"${checker[@]}" -p data || [[ $? == 1 ]]
read_block | cmp good -
"${checker[@]}" -fn data
