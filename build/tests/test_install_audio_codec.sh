#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
WORK_DIR="$(mktemp -d /tmp/artemis-install-audio-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root with spaces"
FIXTURE_REPO="$WORK_DIR/repo with spaces"
STUB_DIR="$WORK_DIR/bin"
TEST_SCRIPTS="$WORK_DIR/scripts"
VENDOR_REL=src/kernel/cs4282p/vendor/cs530x
MACHINE_REL=src/kernel/cs4282p/artemis-cs4282p-driver
export ARTEMIS_KERNEL_RELEASE=6.18.50+rpt-rpi-v8-rt
export ARTEMIS_AUDIO_CODEC=cs4282p
export ARTEMIS_REPO_ROOT="$FIXTURE_REPO"
export ARTEMIS_TEST_CALL_LOG="$WORK_DIR/chroot.log"
export ARTEMIS_TEST_CURL_LOG="$WORK_DIR/curl.log"
export ARTEMIS_TEST_DEPMOD_LOG="$WORK_DIR/depmod.log"
export ARTEMIS_TEST_UPSTREAM_SOURCES="$REPO_ROOT/$VENDOR_REL"
export ARTEMIS_TEST_MACHINE_DIR="$ROOT_DIR/usr/src/artemis-cs4282p-driver"
unset ARTEMIS_CS4282P_CODEC_REF

mkdir -p "$ROOT_DIR/lib/modules/$ARTEMIS_KERNEL_RELEASE/build/include/sound" \
  "$FIXTURE_REPO/src/kernel/cs4282p/vendor" "$STUB_DIR" "$TEST_SCRIPTS"
cp "$REPO_ROOT/build/scripts/install_audio_codec.sh" "$REPO_ROOT/build/scripts/lib.sh" "$TEST_SCRIPTS/"
cp -a "$REPO_ROOT/$MACHINE_REL" "$FIXTURE_REPO/src/kernel/cs4282p/"
cp -a "$REPO_ROOT/$VENDOR_REL" "$FIXTURE_REPO/src/kernel/cs4282p/vendor/"
printf 'snd_soc_component_to_dapm\n' > "$ROOT_DIR/lib/modules/$ARTEMIS_KERNEL_RELEASE/build/include/sound/soc-component.h"

# Execute the generated installer in a temporary tree with build tools stubbed.
# Keep real source staging, checksum checks, patch application and file installs.
cat > "$TEST_SCRIPTS/chroot_exec.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
script="$2"
shift 2
printf '%s\n' "$*" >> "$ARTEMIS_TEST_CALL_LOG"
sed \
  -e "s|\"/usr/src/|\"$root_dir/usr/src/|g" \
  -e "s|\"/lib/modules/|\"$root_dir/lib/modules/|g" \
  -e "s|/boot/firmware|\"$root_dir/boot/firmware\"|g" \
  "$root_dir$script" > "$root_dir/tmp/test-install.sh"
bash -n "$root_dir/tmp/test-install.sh"
bash "$root_dir/tmp/test-install.sh" "$@"
EOF

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env bash
if [ "${1:-}" = -u ]; then printf '0\n'; else exec /usr/bin/id "$@"; fi
EOF
cat > "$STUB_DIR/make" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [ "${2:-}" = clean ]; then exit 0; fi
case "${PWD##*/}" in
  artemis-cs4282p-driver)
    printf 'test machine module\n' > snd-soc-artemis-cs4282p.ko
    ;;
  artemis-cs4282p-codec-driver)
    git apply --reverse --check "$ARTEMIS_TEST_MACHINE_DIR/cs530x-volume-controls.patch"
    printf 'test codec module\n' > snd-soc-cs530x.ko
    printf 'test bus module\n' > snd-soc-cs530x-i2c.ko
    ;;
  *) exit 1 ;;
esac
EOF
cat > "$STUB_DIR/dtc" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
while [ "$#" -gt 0 ]; do
  if [ "$1" = -o ]; then printf 'test overlay\n' > "$2"; exit 0; fi
  shift
done
exit 1
EOF
cat > "$STUB_DIR/modinfo" <<'EOF'
#!/usr/bin/env bash
printf '%s SMP preempt mod_unload aarch64\n' "$ARTEMIS_KERNEL_RELEASE"
EOF
cat > "$STUB_DIR/depmod" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$ARTEMIS_TEST_DEPMOD_LOG"
EOF
cat > "$STUB_DIR/curl" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
url="${!#}"
printf '%s\n' "$url" >> "$ARTEMIS_TEST_CURL_LOG"
# Default builds must never invoke curl. Custom refs get a local test response.
[ "${ARTEMIS_CS4282P_CODEC_REF:-}" = test-custom-ref ] || exit 99
case "$url" in
  https://raw.githubusercontent.com/torvalds/linux/test-custom-ref/sound/soc/codecs/cs530x.c|\
  https://raw.githubusercontent.com/torvalds/linux/test-custom-ref/sound/soc/codecs/cs530x.h|\
  https://raw.githubusercontent.com/torvalds/linux/test-custom-ref/sound/soc/codecs/cs530x-i2c.c)
    cp "$ARTEMIS_TEST_UPSTREAM_SOURCES/${url##*/}" .
    ;;
  *) exit 98 ;;
esac
EOF
chmod +x "$TEST_SCRIPTS/chroot_exec.sh" "$STUB_DIR/"*
export PATH="$STUB_DIR:$PATH"
INSTALLER="$TEST_SCRIPTS/install_audio_codec.sh"

"$INSTALLER" "$ROOT_DIR" > "$WORK_DIR/install.log" 2>&1
[ ! -e "$ARTEMIS_TEST_CURL_LOG" ]
grep -qF 'using verified vendored CS530x sources' "$WORK_DIR/install.log"
grep -qF 'vendored' "$ARTEMIS_TEST_CALL_LOG"
for module in snd-soc-artemis-cs4282p snd-soc-cs530x snd-soc-cs530x-i2c; do
  test -s "$ROOT_DIR/lib/modules/$ARTEMIS_KERNEL_RELEASE/updates/$module.ko.xz"
done
test -s "$ROOT_DIR/boot/firmware/overlays/artemis-cs4282p.dtbo"
test -s "$ARTEMIS_TEST_DEPMOD_LOG"
(cd "$FIXTURE_REPO/$VENDOR_REL" && sha256sum --check --status SHA256SUMS)

# An already patched or partially built working tree is replaced on retry.
codec_dir="$ROOT_DIR/usr/src/artemis-cs4282p-codec-driver"
printf 'stale build file\n' > "$codec_dir/stale.o"
"$INSTALLER" "$ROOT_DIR" > "$WORK_DIR/retry.log" 2>&1
[ ! -e "$codec_dir/stale.o" ]
[ ! -e "$ARTEMIS_TEST_CURL_LOG" ]
test "$(wc -l < "$ARTEMIS_TEST_CALL_LOG")" -eq 2

# Missing/corrupt vendored data must fail before chroot, without a download.
rm "$FIXTURE_REPO/$VENDOR_REL/cs530x.h"
if "$INSTALLER" "$ROOT_DIR" > "$WORK_DIR/missing.log" 2>&1; then
  printf 'expected missing vendored source to fail\n' >&2
  exit 1
fi
grep -qF 'missing vendored CS530x file:' "$WORK_DIR/missing.log"
cp "$REPO_ROOT/$VENDOR_REL/cs530x.h" "$FIXTURE_REPO/$VENDOR_REL/"
printf '\ncorrupted\n' >> "$FIXTURE_REPO/$VENDOR_REL/cs530x.c"
if "$INSTALLER" "$ROOT_DIR" > "$WORK_DIR/corrupt.log" 2>&1; then
  printf 'expected corrupted vendored source to fail\n' >&2
  exit 1
fi
grep -qF 'vendored CS530x checksum verification failed:' "$WORK_DIR/corrupt.log"
[ ! -e "$ARTEMIS_TEST_CURL_LOG" ]
test "$(wc -l < "$ARTEMIS_TEST_CALL_LOG")" -eq 2

# A custom ref uses its own download path even if vendored files are damaged.
ARTEMIS_CS4282P_CODEC_REF=test-custom-ref "$INSTALLER" "$ROOT_DIR" > "$WORK_DIR/custom.log" 2>&1
test "$(wc -l < "$ARTEMIS_TEST_CURL_LOG")" -eq 3
grep -qF 'test-custom-ref download' "$ARTEMIS_TEST_CALL_LOG"
test "$(wc -l < "$ARTEMIS_TEST_CALL_LOG")" -eq 3

ARTEMIS_AUDIO_CODEC=none "$INSTALLER" "$ROOT_DIR" > "$WORK_DIR/none.log" 2>&1
test "$(wc -l < "$ARTEMIS_TEST_CALL_LOG")" -eq 3
(cd "$REPO_ROOT/$VENDOR_REL" && sha256sum --check --status SHA256SUMS)
printf 'install_audio_codec vendored source tests passed\n'
