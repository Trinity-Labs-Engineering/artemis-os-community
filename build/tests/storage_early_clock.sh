#!/usr/bin/env bash
# Native ARM64. Inputs are read-only. Work exclusively on a disposable regular file.
# Usage: storage_early_clock.sh EXTRACTED_INITRD FACTORY_P7_COPY
set -euo pipefail
rd=$(realpath "${1:?unpacked initramfs root}")
p7=$(realpath "${2:?raw factory p7 file}")
[[ -f $p7 && $(stat -c %s "$p7") == 8589934592 && $(uname -m) == aarch64 ]]
lib=$rd/usr/lib/aarch64-linux-gnu
test -x "$lib/ld-linux-aarch64.so.1"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
unset SOURCE_DATE_EPOCH E2FSCK_TIME E2FSPROGS_FAKE_TIME
gcc -shared -fPIC -o clock.so -xc - <<'C'
#include <time.h>
time_t time(time_t *p) { if (p) *p = 9; return 9; }
C
tool() {
    local cmd=$1
    shift
    "$lib/ld-linux-aarch64.so.1" --library-path "$lib" --preload "$PWD/clock.so" \
        "$rd/usr/sbin/$cmd" "$@" data
}
cp --sparse=always "$p7" data
truncate -s 41315991552 data
# Exercise the exact packaged binaries, first on the stale field fixture.
if [[ $(sha256sum "$p7" | cut -d' ' -f1) == 4c6aa031a3d5b8f899c20aac2d5ce0d40d99c06a9c6dbc18f12ab9e30538f66d ]]; then
    for attempt in 1 2; do
        tool e2fsck -fp
        if tool resize2fs 2>refusal; then exit 1; fi
        grep -F "Please run 'e2fsck -f " refusal
    done
fi
# Evaluate the shipped environment selection with Python's clock at epoch+9.
floor=$(python3 -BS - "$rd" <<'PY'
import sys
from pathlib import Path
rd = Path(sys.argv[1])
sys.path.insert(0, str(rd/'usr/local/lib/artemis'))
import storage
storage.POLICY = rd/'etc/artemis/storage.json'
storage.time.time = lambda: 9
storage.log = lambda *args: None
env = storage.tool_environment()
assert env['E2FSCK_TIME'] == env['E2FSPROGS_FAKE_TIME']
print(env['E2FSCK_TIME'])
PY
)
export E2FSCK_TIME=$floor E2FSPROGS_FAKE_TIME=$floor
tool e2fsck -fp
tool resize2fs
tool e2fsck -fn
python3 -BS - "$rd" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1])/'usr/local/lib/artemis'))
import storage
size, mounted, _, checked = storage.report_ext(Path('data'))
assert size == 41315991552 and checked >= mounted
PY
