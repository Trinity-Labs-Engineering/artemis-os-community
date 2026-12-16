#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
BUILD_PACKAGE="$REPO_ROOT/build/scripts/build_guitarix_package.sh"
VERIFY_SOURCE="$REPO_ROOT/build/scripts/verify_guitarix_source.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-build-guitarix-package-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

WAF_LOG_FIXTURE="$WORK_DIR/waf-build.log"
cat > "$WAF_LOG_FIXTURE" <<'EOF'
[123/456] Compiling src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp
['/usr/bin/g++', '-DNAM_SAMPLE_FLOAT', '-DNAM_ENABLE_A2_FAST', '-Ofast', '-mcpu=cortex-a76', '-mtune=cortex-a76', '-c', '../src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp', '-o', 'a2_fast.cpp.1.o']
../src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp:123:5: warning: fixture
['/usr/bin/ar', 'rcs', 'libnam.a', 'a2_fast.cpp.1.o']
EOF
A2_COMPILE_FIXTURE="$(
  awk \
    -v source='a2_fast.cpp' \
    'index($0, source) && (index($0, "\047-c\047") || index($0, "\"-c\"") || $0 ~ /(^|[[:space:]])-c([[:space:]]|$)/) {
       command = $0
     }
     END { if (command != "") print command }' \
    "$WAF_LOG_FIXTURE"
)"
case "$A2_COMPILE_FIXTURE" in
  *"'/usr/bin/g++'"*"-DNAM_SAMPLE_FLOAT"*"-DNAM_ENABLE_A2_FAST"*"-Ofast"*) ;;
  *)
    printf 'A2 Waf command selector chose the wrong log line: %s\n' "$A2_COMPILE_FIXTURE" >&2
    exit 1
    ;;
esac

ROOT_DIR="$WORK_DIR/root"
SOURCE_DIR="$WORK_DIR/guitarix"
STUB_DIR="$WORK_DIR/bin"
OUTPUT_DEB="$WORK_DIR/output with spaces/artemis-guitarix.deb"
mkdir -p \
  "$ROOT_DIR/etc" \
  "$ROOT_DIR/tmp" \
  "$SOURCE_DIR/trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet" \
  "$SOURCE_DIR/trunk/src/NAM/NeuralAmpModelerCore/tools/test" \
  "$SOURCE_DIR/trunk/src/NAM/NeuralAmpModelerCore/Dependencies/AudioDSPTools/dsp" \
  "$SOURCE_DIR/trunk/src/gx_head/engine" \
  "$SOURCE_DIR/trunk/src/headers" \
  "$SOURCE_DIR/trunk/src/RTNeural/RTNeural/RTNeural" \
  "$STUB_DIR"

cat > "$ROOT_DIR/etc/os-release" <<'EOF'
ID=debian
VERSION_ID="13"
EOF
cat > "$SOURCE_DIR/trunk/wscript" <<'EOF'
VERSION='0.47.1'
EOF
cp "$REPO_ROOT/src/guitarix/trunk/src/NAM/wscript" "$SOURCE_DIR/trunk/src/NAM/wscript"
printf '%s\n' "nam_cxx_flags = ['-DNAM_ENABLE_A2_FAST']" > "$SOURCE_DIR/trunk/src/gx_head/wscript"
cat > "$SOURCE_DIR/trunk/waf" <<'EOF'
#!/usr/bin/env sh
exit 0
EOF
chmod +x "$SOURCE_DIR/trunk/waf"
cat > "$SOURCE_DIR/trunk/COPYING" <<'EOF'
Fixture Guitarix GPL license text.
EOF
touch \
  "$SOURCE_DIR/trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.cpp" \
  "$SOURCE_DIR/trunk/src/NAM/NeuralAmpModelerCore/Dependencies/AudioDSPTools/dsp/dsp.cpp" \
  "$SOURCE_DIR/trunk/src/RTNeural/RTNeural/RTNeural/RTNeural.h"
while IFS= read -r nam_source; do
  real_nam_source="$REPO_ROOT/src/guitarix/trunk/src/NAM/${nam_source#./}"
  [ -f "$real_nam_source" ] || continue
  nam_fixture="$SOURCE_DIR/trunk/src/NAM/${nam_source#./}"
  mkdir -p "$(dirname "$nam_fixture")"
  touch "$nam_fixture"
done < <(
  sed -n \
    "s|^[[:space:]]*'\\(\\./NeuralAmpModelerCore/NAM/[^']*\\.cpp\\)',[[:space:]]*$|\\1|p" \
    "$SOURCE_DIR/trunk/src/NAM/wscript"
)
for relative_path in \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/calibration.h \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/container.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/container.h \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/tools/test/test_a2_fast.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/tools/test/test_container.cpp \
  trunk/src/gx_head/engine/gx_internal_plugins.cpp \
  trunk/src/gx_head/engine/gx_neural_plugins.cpp \
  trunk/src/gx_head/engine/jsonrpc.cpp \
  trunk/src/headers/gx_neural_plugins.h
do
  cp "$REPO_ROOT/src/guitarix/$relative_path" "$SOURCE_DIR/$relative_path"
done
git -C "$SOURCE_DIR" init -q
git -C "$SOURCE_DIR" add .
git -C "$SOURCE_DIR" \
  -c user.name='Artemis Test' \
  -c user.email='artemis-test@example.invalid' \
  commit -qm 'fixture source'
SOURCE_COMMIT="$(git -C "$SOURCE_DIR" rev-parse HEAD)"

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod +x "$STUB_DIR/id"

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
script="$1"
shift
test "$script" = "/tmp/artemis-build-guitarix-package.sh"
test "$1" = "0.47.1"
test "$2" = "$ARTEMIS_TEST_SOURCE_COMMIT"
test "$3" = "8"
test "$4" = "1"
test "$5" = "artemis-cm5-cortex-a76"
test "$6" = "3"
test "$7" = "debian"
test "$8" = "13"
test "$9" = "/var/tmp/artemis-guitarix-package-build"
test "${10}" = "0"
test "${11}" = "cortex-a76"
build_work_root="$root_dir$9"
bash -n "$root_dir$script"

test -f "$build_work_root/source/trunk/waf"
test -f "$build_work_root/source-metadata"
grep -qF "commit=$ARTEMIS_TEST_SOURCE_COMMIT" "$build_work_root/source-metadata"
grep -qF 'source_integration=nam-a2-runtime-v1' "$build_work_root/source-metadata"
grep -qF 'jack_gate_rpc=jack_status,jack_activate,jack_deactivate' "$build_work_root/source-metadata"
grep -qF 'NeuralAmpModelerCore/NAM/calibration.cpp' \
  "$build_work_root/source/trunk/src/NAM/wscript"
test -f "$build_work_root/source/trunk/src/NAM/NeuralAmpModelerCore/NAM/calibration.h"
grep -qF 'static_cast<size_t>(num_frames) * Channels * sizeof(float)' \
  "$build_work_root/source/trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp"
! grep -qF 'static_cast<size_t>(mbs) * Channels * sizeof(float)' \
  "$build_work_root/source/trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp"
grep -qF 'GetRuntimeDSPInfo' \
  "$build_work_root/source/trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h"
grep -qF 'jw.write_key("namRuntime")' \
  "$build_work_root/source/trunk/src/gx_head/engine/jsonrpc.cpp"
grep -qF 'jw.write_key("namRuntimes")' \
  "$build_work_root/source/trunk/src/gx_head/engine/jsonrpc.cpp"
awk '
  /^class NeuralAmp: public PluginDef/ { in_single = 1 }
  in_single && /runtime_status_generation = 0/ { found_single_state = 1 }
  in_single && /void publish_runtime_status/ { found_single_method = 1 }
  /^class NeuralAmpMulti: public PluginDef/ {
    in_single = 0
    in_multi = 1
  }
  in_multi && /runtime_status_generation_a = 0/ { found_multi_state = 1 }
  in_multi && /void publish_runtime_status/ { found_multi_method = 1 }
  /^class RtNeural: public PluginDef/ { in_multi = 0 }
  END {
    exit !(found_single_state && found_single_method &&
           found_multi_state && found_multi_method)
  }
' "$build_work_root/source/trunk/src/headers/gx_neural_plugins.h"
grep -qF 'apt-get install --no-install-recommends -y "${build_dependencies[@]}"' "$root_dir$script"
grep -qF 'libgtkmm-3.0-dev' "$root_dir$script"
grep -qF 'libjack-jackd2-dev' "$root_dir$script"
grep -qF './waf install --destdir="$package_root"' "$root_dir$script"
grep -qF -- '-mcpu=cortex-a76' "$root_dir$script"
grep -qF -- '-DNAM_ENABLE_A2_FAST' "$root_dir$script"
grep -qF -- '-DNAM_SAMPLE_FLOAT' "$root_dir$script"
grep -qF 'EIGEN_VECTORIZE_NEON' "$root_dir$script"
grep -qF 'a2_neon_codegen_verified=1' "$root_dir$script"
grep -qF 'a2_ring_mirror=current-block' "$root_dir$script"
grep -qF 'nam_runtime_identity=instantiated-dsp-v1' "$root_dir$script"
grep -qF 'staged Guitarix binary is missing required RPC method' "$root_dir$script"
grep -qF 'jack_gate_rpc=jack_status,jack_activate,jack_deactivate' "$root_dir$script"
grep -qF 'X-Artemis-JACK-Gate-RPC: jack_status,jack_activate,jack_deactivate' "$root_dir$script"
grep -qF 'X-Artemis-NAM-Runtime-Identity: instantiated-dsp-v1' "$root_dir$script"
grep -qF 'X-Artemis-Eigen-Vectorization: neon' "$root_dir$script"
grep -qF 'a2_fast.cpp' "$root_dir$script"
grep -qF 'index($0, "\047-c\047")' "$root_dir$script"
grep -qF 'A2 fast-path compile command is missing NAM_ENABLE_A2_FAST' "$root_dir$script"
! grep -qF "grep -F 'a2_fast.cpp' \"\$build_log\" | tail -n 1" "$root_dir$script"
grep -qF 'dpkg-shlibdeps' "$root_dir$script"
grep -qF 'apt-get purge -y "${introduced_packages[@]}"' "$root_dir$script"
grep -qF 'X-Artemis-Source-Commit:' "$root_dir$script"
grep -qF 'X-Artemis-Target-ID:' "$root_dir$script"
grep -qF 'X-Artemis-Build-Profile:' "$root_dir$script"
grep -qF 'dpkg-deb --root-owner-group --build' "$root_dir$script"

if [ "${ARTEMIS_TEST_CHROOT_FAIL:-0}" = 1 ]; then
  printf 'fixture compiler was killed under memory pressure\n' > "$build_work_root/waf-build.log"
  exit 73
fi

printf 'fixture complete Guitarix Debian package\n' > "$build_work_root/artemis-guitarix-package.deb"
EOF
chmod +x "$CHROOT_STUB"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_GUITARIX_SOURCE="$SOURCE_DIR" \
  ARTEMIS_TEST_SOURCE_COMMIT="$SOURCE_COMMIT" \
  "$BUILD_PACKAGE" "$ROOT_DIR" "$OUTPUT_DEB"

test -s "$OUTPUT_DEB"
test -s "${OUTPUT_DEB}.sha256"
EXPECTED_SHA="$(sha256sum "$OUTPUT_DEB" | awk '{print $1}')"
read -r SIDECAR_SHA SIDECAR_NAME < "${OUTPUT_DEB}.sha256"
test "$SIDECAR_SHA" = "$EXPECTED_SHA"
test "$SIDECAR_NAME" = "$(basename "$OUTPUT_DEB")"
test ! -e "$ROOT_DIR/var/tmp/artemis-guitarix-package-build"
test ! -e "$ROOT_DIR/tmp/artemis-build-guitarix-package.sh"

BROKEN_SOURCE_DIR="$WORK_DIR/guitarix-missing-runtime-contract"
cp -a "$SOURCE_DIR" "$BROKEN_SOURCE_DIR"
sed -i 's/GetRuntimeDSPInfo/RemovedRuntimeDSPInfo/g' \
  "$BROKEN_SOURCE_DIR/trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h"
git -C "$BROKEN_SOURCE_DIR" add trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h
git -C "$BROKEN_SOURCE_DIR" \
  -c user.name='Artemis Test' \
  -c user.email='artemis-test@example.invalid' \
  commit -qm 'break runtime contract'
if "$VERIFY_SOURCE" "$BROKEN_SOURCE_DIR" >"$WORK_DIR/broken-source.out" 2>&1; then
  printf 'Guitarix source without runtime identity unexpectedly passed verification\n' >&2
  exit 1
fi
grep -qF 'NAM runtime identity is not integrated' "$WORK_DIR/broken-source.out"

if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_GUITARIX_SOURCE="$SOURCE_DIR" \
  ARTEMIS_TEST_SOURCE_COMMIT="$SOURCE_COMMIT" \
  ARTEMIS_TEST_CHROOT_FAIL=1 \
  "$BUILD_PACKAGE" "$ROOT_DIR" "$WORK_DIR/failed.deb" >"$WORK_DIR/failed.out" 2>&1; then
  printf 'failed Guitarix package fixture unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'fixture compiler was killed under memory pressure' "$WORK_DIR/failed.deb.build.log"
grep -qF 'preserved failed Guitarix Waf log' "$WORK_DIR/failed.out"
test ! -e "$ROOT_DIR/var/tmp/artemis-guitarix-package-build"
test ! -e "$ROOT_DIR/tmp/artemis-build-guitarix-package.sh"

if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_GUITARIX_SOURCE="$SOURCE_DIR" \
  ARTEMIS_TEST_SOURCE_COMMIT="$SOURCE_COMMIT" \
  ARTEMIS_GUITARIX_BUILD_WORKDIR=/var/tmp/../../etc \
  "$BUILD_PACKAGE" "$ROOT_DIR" "$WORK_DIR/unsafe.deb" >"$WORK_DIR/unsafe.out" 2>&1; then
  printf 'unsafe work-directory override unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'must be a dedicated directory below /tmp, /var/tmp, or /data/artemis-build' "$WORK_DIR/unsafe.out"
test -f "$ROOT_DIR/etc/os-release"

printf 'dirty\n' > "$SOURCE_DIR/dirty-file"
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_GUITARIX_SOURCE="$SOURCE_DIR" \
  ARTEMIS_TEST_SOURCE_COMMIT="$SOURCE_COMMIT" \
  "$BUILD_PACKAGE" "$ROOT_DIR" "$WORK_DIR/dirty.deb" >"$WORK_DIR/dirty.out" 2>&1; then
  printf 'dirty source package build unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'source tree is dirty' "$WORK_DIR/dirty.out"

printf 'build_guitarix_package fixture tests passed\n'
