#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: build_guitarix_package.sh ROOT_DIR OUTPUT.deb

Builds the tracked Guitarix source in a mounted Debian ARM64 root filesystem,
stages the complete Waf install with DESTDIR, and emits an installable Debian
package plus OUTPUT.deb.sha256. This slow, explicit builder installs its
one-time compiler and development dependencies into ROOT_DIR; use a disposable
package-building root filesystem rather than a production image when possible.

Optional:
  ARTEMIS_GUITARIX_SOURCE=PATH       Guitarix checkout, default:
                                     <repo>/src/guitarix
  ARTEMIS_GUITARIX_VERSION=VER       Expected source version, default: 0.47.1
  ARTEMIS_GUITARIX_BUILD_JOBS=N      Parallel waf build jobs, default: 8
  ARTEMIS_GUITARIX_OPTIMIZATION=0    Build the portable ARM64 fallback instead
                                     of the default CM5 Cortex-A76 profile
  ARTEMIS_GUITARIX_TARGET_CPU=CPU    Optimized target CPU, default: cortex-a76
  ARTEMIS_GUITARIX_BUILD_PROFILE=ID  Artifact profile, default:
                                     artemis-cm5-cortex-a76 (or
                                     artemis-cm5-generic when optimization is 0)
  ARTEMIS_GUITARIX_SOURCE_INTEGRATION=ID
                                     Source-native capability contract, default:
                                     nam-a2-runtime-v1
  ARTEMIS_GUITARIX_PACKAGE_REVISION=N
                                     Package revision, default: 3
  ARTEMIS_GUITARIX_TARGET_ID=ID      Required target OS ID, default: debian
  ARTEMIS_GUITARIX_TARGET_VERSION=V  Required target VERSION_ID, default: 13
  ARTEMIS_GUITARIX_BUILD_WORKDIR=PATH
                                     Chroot work directory, default:
                                     /var/tmp/artemis-guitarix-package-build
  ARTEMIS_GUITARIX_CLEAN_BUILD_DEPS=1
                                     Remove packages introduced solely for this
                                     build before returning (used by the image
                                     builder's explicit source fallback)
USAGE
}

validate_uint() {
  case "$1" in
    ''|*[!0-9]*)
      die "$2 must be a positive integer"
      ;;
  esac
  [ "$1" -gt 0 ] || die "$2 must be a positive integer"
}

validate_identifier() {
  case "$1" in
    ''|*[!a-zA-Z0-9.+~-]*)
      die "$2 contains unsupported characters: $1"
      ;;
  esac
}

source_version() {
  sed -n "s/^VERSION=['\"]\\([^'\"]*\\)['\"]$/\\1/p" "$1/trunk/wscript" | head -n 1
}

os_release_value() {
  local file="$1"
  local key="$2"
  local value

  value="$(sed -n "s/^${key}=//p" "$file" | head -n 1)"
  value="${value#\"}"
  value="${value%\"}"
  value="${value#\'}"
  value="${value%\'}"
  printf '%s\n' "$value"
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 2 ] || { usage >&2; exit 2; }

require_root
require_cmd git
require_cmd realpath
require_cmd rsync
require_cmd sha256sum

ROOT_DIR="$1"
OUTPUT_DEB="$2"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
GUITARIX_SOURCE="${ARTEMIS_GUITARIX_SOURCE:-$REPO_ROOT/src/guitarix}"
EXPECTED_VERSION="${ARTEMIS_GUITARIX_VERSION:-0.47.1}"
BUILD_JOBS="${ARTEMIS_GUITARIX_BUILD_JOBS:-8}"
ENABLE_OPTIMIZATION="${ARTEMIS_GUITARIX_OPTIMIZATION:-1}"
TARGET_CPU="${ARTEMIS_GUITARIX_TARGET_CPU:-cortex-a76}"
PACKAGE_REVISION="${ARTEMIS_GUITARIX_PACKAGE_REVISION:-3}"
EXPECTED_TARGET_ID="${ARTEMIS_GUITARIX_TARGET_ID:-debian}"
EXPECTED_TARGET_VERSION="${ARTEMIS_GUITARIX_TARGET_VERSION:-13}"
BUILD_WORK_ROOT="${ARTEMIS_GUITARIX_BUILD_WORKDIR:-/var/tmp/artemis-guitarix-package-build}"
CLEAN_BUILD_DEPS="${ARTEMIS_GUITARIX_CLEAN_BUILD_DEPS:-0}"
STAGED_SOURCE="$BUILD_WORK_ROOT/source"
STAGED_METADATA="$BUILD_WORK_ROOT/source-metadata"
CHROOT_SCRIPT="/tmp/artemis-build-guitarix-package.sh"
CHROOT_OUTPUT="$BUILD_WORK_ROOT/artemis-guitarix-package.deb"
CHROOT_BUILD_LOG="$BUILD_WORK_ROOT/waf-build.log"
TEMP_OUTPUT=""
TEMP_SHA=""
FAILURE_LOG=""
SOURCE_VERIFIER="$SCRIPT_DIR/verify_guitarix_source.sh"
SOURCE_INTEGRATION="${ARTEMIS_GUITARIX_SOURCE_INTEGRATION:-nam-a2-runtime-v1}"
JACK_GATE_RPC_CONTRACT="jack_status,jack_activate,jack_deactivate"

case "$ENABLE_OPTIMIZATION" in
  0)
    DEFAULT_BUILD_PROFILE="artemis-cm5-generic"
    EFFECTIVE_TARGET_CPU="generic"
    ;;
  1)
    DEFAULT_BUILD_PROFILE="artemis-cm5-cortex-a76"
    [ "$TARGET_CPU" = "cortex-a76" ] ||
      die "optimized Guitarix packages currently require ARTEMIS_GUITARIX_TARGET_CPU=cortex-a76"
    EFFECTIVE_TARGET_CPU="$TARGET_CPU"
    ;;
  *)
    die "ARTEMIS_GUITARIX_OPTIMIZATION must be 0 or 1"
    ;;
esac
BUILD_PROFILE="${ARTEMIS_GUITARIX_BUILD_PROFILE:-$DEFAULT_BUILD_PROFILE}"

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
ROOT_DIR="$(cd "$ROOT_DIR" && pwd -P)"
[ -f "$ROOT_DIR/etc/os-release" ] || die "target os-release not found: $ROOT_DIR/etc/os-release"
[ -d "$GUITARIX_SOURCE" ] || die "Guitarix source not found: $GUITARIX_SOURCE"
[ -x "$SOURCE_VERIFIER" ] || die "Guitarix source verifier is not executable: $SOURCE_VERIFIER"
case "$BUILD_WORK_ROOT" in
  /*) ;;
  *) die "ARTEMIS_GUITARIX_BUILD_WORKDIR must be an absolute path" ;;
esac
BUILD_WORK_ROOT="$(realpath -m -- "$BUILD_WORK_ROOT")"
case "$BUILD_WORK_ROOT" in
  /tmp/?*|/var/tmp/?*|/data/artemis-build/?*) ;;
  *) die "ARTEMIS_GUITARIX_BUILD_WORKDIR must be a dedicated directory below /tmp, /var/tmp, or /data/artemis-build: $BUILD_WORK_ROOT" ;;
esac
case "$OUTPUT_DEB" in
  *.deb) ;;
  *) die "Guitarix package output must end in .deb: $OUTPUT_DEB" ;;
esac
if [ -n "$BUILD_JOBS" ]; then
  validate_uint "$BUILD_JOBS" "ARTEMIS_GUITARIX_BUILD_JOBS"
fi
validate_uint "$PACKAGE_REVISION" "ARTEMIS_GUITARIX_PACKAGE_REVISION"
validate_identifier "$EXPECTED_VERSION" "ARTEMIS_GUITARIX_VERSION"
validate_identifier "$BUILD_PROFILE" "ARTEMIS_GUITARIX_BUILD_PROFILE"
validate_identifier "$EFFECTIVE_TARGET_CPU" "ARTEMIS_GUITARIX_TARGET_CPU"
validate_identifier "$EXPECTED_TARGET_ID" "ARTEMIS_GUITARIX_TARGET_ID"
validate_identifier "$EXPECTED_TARGET_VERSION" "ARTEMIS_GUITARIX_TARGET_VERSION"
validate_identifier "$SOURCE_INTEGRATION" "ARTEMIS_GUITARIX_SOURCE_INTEGRATION"
case "$CLEAN_BUILD_DEPS" in
  0|1) ;;
  *) die "ARTEMIS_GUITARIX_CLEAN_BUILD_DEPS must be 0 or 1" ;;
esac

for required in \
  trunk/waf \
  trunk/wscript \
  trunk/COPYING \
  trunk/src/NAM/wscript \
  trunk/src/gx_head/wscript \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/calibration.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/calibration.h \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/NAM/wavenet/a2_fast.cpp \
  trunk/src/NAM/NeuralAmpModelerCore/Dependencies/AudioDSPTools/dsp/dsp.cpp \
  trunk/src/RTNeural/RTNeural/RTNeural/RTNeural.h
do
  [ -e "$GUITARIX_SOURCE/$required" ] ||
    die "missing Guitarix source path $required; run scripts/bootstrap.sh before building the package"
done

GUITARIX_VERSION="$(source_version "$GUITARIX_SOURCE")"
[ -n "$GUITARIX_VERSION" ] || die "could not read Guitarix VERSION from $GUITARIX_SOURCE/trunk/wscript"
[ "$GUITARIX_VERSION" = "$EXPECTED_VERSION" ] ||
  die "Guitarix source version is $GUITARIX_VERSION, expected $EXPECTED_VERSION"

GUITARIX_COMMIT="$(git -C "$GUITARIX_SOURCE" rev-parse HEAD 2>/dev/null || true)"
[ -n "$GUITARIX_COMMIT" ] || die "could not determine Guitarix source commit at $GUITARIX_SOURCE"
if [ -n "$(git -C "$GUITARIX_SOURCE" status --porcelain --ignore-submodules=none 2>/dev/null)" ]; then
  die "Guitarix source tree is dirty; commit or remove changes before producing a reusable package"
fi
for rpc_method in jack_status jack_activate jack_deactivate; do
  grep -Fq "FUNCTION($rpc_method)" \
    "$GUITARIX_SOURCE/trunk/src/gx_head/engine/jsonrpc.cpp" ||
    die "Guitarix source does not implement required RPC method $rpc_method"
done
"$SOURCE_VERIFIER" "$GUITARIX_SOURCE" "$GUITARIX_COMMIT"

TARGET_ID="$(os_release_value "$ROOT_DIR/etc/os-release" ID)"
TARGET_VERSION="$(os_release_value "$ROOT_DIR/etc/os-release" VERSION_ID)"
[ "$TARGET_ID" = "$EXPECTED_TARGET_ID" ] ||
  die "Guitarix package target OS is $TARGET_ID, expected $EXPECTED_TARGET_ID"
[ "$TARGET_VERSION" = "$EXPECTED_TARGET_VERSION" ] ||
  die "Guitarix package target VERSION_ID is $TARGET_VERSION, expected $EXPECTED_TARGET_VERSION"

if [[ "$OUTPUT_DEB" != /* ]]; then
  OUTPUT_DEB="$(pwd -P)/$OUTPUT_DEB"
fi
mkdir -p "$(dirname "$OUTPUT_DEB")"
FAILURE_LOG="${OUTPUT_DEB}.build.log"
rm -f "$FAILURE_LOG"

cleanup() {
  local status="$?"
  trap - EXIT
  if [ "$status" -ne 0 ] && [ -s "$ROOT_DIR$CHROOT_BUILD_LOG" ]; then
    if install -m 0644 "$ROOT_DIR$CHROOT_BUILD_LOG" "$FAILURE_LOG"; then
      warn "preserved failed Guitarix Waf log: $FAILURE_LOG"
    else
      warn "could not preserve failed Guitarix Waf log at $FAILURE_LOG"
    fi
  fi
  rm -rf \
    "$ROOT_DIR$BUILD_WORK_ROOT" \
    "$ROOT_DIR$CHROOT_SCRIPT"
  if [ -n "$TEMP_OUTPUT" ]; then
    rm -f "$TEMP_OUTPUT"
  fi
  if [ -n "$TEMP_SHA" ]; then
    rm -f "$TEMP_SHA"
  fi
  exit "$status"
}
trap cleanup EXIT

log "staging Guitarix $GUITARIX_VERSION source for package build"
rm -rf "$ROOT_DIR$BUILD_WORK_ROOT"
mkdir -p "$ROOT_DIR$STAGED_SOURCE"
rsync -a --delete \
  --exclude '.git' \
  --exclude '.git/' \
  --exclude 'trunk/build/' \
  "$GUITARIX_SOURCE/" "$ROOT_DIR$STAGED_SOURCE/"
NAM_WSCRIPT="$ROOT_DIR$STAGED_SOURCE/trunk/src/NAM/wscript"
NAM_SOURCE_COUNT=0
while IFS= read -r nam_source; do
  NAM_SOURCE_COUNT=$((NAM_SOURCE_COUNT + 1))
  [ -f "${NAM_WSCRIPT%/*}/${nam_source#./}" ] ||
    die "Guitarix NAM Waf source does not exist at locked commit: $nam_source"
done < <(
  sed -n \
    "s|^[[:space:]]*'\\(\\./NeuralAmpModelerCore/NAM/[^']*\\.cpp\\)',[[:space:]]*$|\\1|p" \
    "$NAM_WSCRIPT"
)
[ "$NAM_SOURCE_COUNT" -gt 0 ] ||
  die "Guitarix NAM Waf source list is empty: $NAM_WSCRIPT"
grep -qF 'GetRuntimeDSPInfo' \
  "$ROOT_DIR$STAGED_SOURCE/trunk/src/NAM/NeuralAmpModelerCore/NAM/dsp.h" ||
  die "Guitarix patch did not add instantiated NAM runtime identity"
grep -qF 'jw.write_key("namRuntime")' \
  "$ROOT_DIR$STAGED_SOURCE/trunk/src/gx_head/engine/jsonrpc.cpp" ||
  die "Guitarix patch did not expose NAM runtime identity in bulk diagnostics"
grep -qF 'jw.write_key("namRuntimes")' \
  "$ROOT_DIR$STAGED_SOURCE/trunk/src/gx_head/engine/jsonrpc.cpp" ||
  die "Guitarix patch did not expose the complete NAM plugin inventory"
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
' "$ROOT_DIR$STAGED_SOURCE/trunk/src/headers/gx_neural_plugins.h" ||
  die "Guitarix patch did not add coherent NeuralAmp runtime status state"

{
  printf 'version=%s\n' "$GUITARIX_VERSION"
  printf 'source=src/guitarix\n'
  printf 'commit=%s\n' "$GUITARIX_COMMIT"
  printf 'source_integration=%s\n' "$SOURCE_INTEGRATION"
  printf 'jack_gate_rpc=%s\n' "$JACK_GATE_RPC_CONTRACT"
  printf 'submodules_begin\n'
  git -C "$GUITARIX_SOURCE" submodule status --recursive 2>/dev/null || true
  printf 'submodules_end\n'
} > "$ROOT_DIR$STAGED_METADATA"
chmod 0644 "$ROOT_DIR$STAGED_METADATA"

cat > "$ROOT_DIR$CHROOT_SCRIPT" <<'CHROOT_BUILD'
#!/usr/bin/env bash
set -euo pipefail
umask 022

expected_version="$1"
source_commit="$2"
build_jobs="$3"
enable_optimization="$4"
build_profile="$5"
package_revision="$6"
expected_target_id="$7"
expected_target_version="$8"
build_work_root="$9"
clean_build_deps="${10}"
target_cpu="${11}"
source_dir="$build_work_root/source/trunk"
source_metadata="$build_work_root/source-metadata"
package_root="$build_work_root/package-root"
package_output="$build_work_root/artemis-guitarix-package.deb"
build_log="$build_work_root/waf-build.log"
source_integration="$(sed -n 's/^source_integration=//p' "$source_metadata" | tail -n 1)"

fail() {
  printf '[artemis-build] error: %s\n' "$*" >&2
  exit 1
}

os_release_value() {
  local key="$1"
  local value
  value="$(sed -n "s/^${key}=//p" /etc/os-release | head -n 1)"
  value="${value#\"}"
  value="${value%\"}"
  value="${value#\'}"
  value="${value%\'}"
  printf '%s\n' "$value"
}

command -v apt-get >/dev/null 2>&1 || fail "apt-get is required to install Guitarix package build dependencies"
command -v dpkg >/dev/null 2>&1 || fail "dpkg is required to build the Guitarix Debian package"

target_id="$(os_release_value ID)"
target_version="$(os_release_value VERSION_ID)"
target_arch="$(dpkg --print-architecture)"
[ "$target_id" = "$expected_target_id" ] ||
  fail "target OS is $target_id, expected $expected_target_id"
[ "$target_version" = "$expected_target_version" ] ||
  fail "target VERSION_ID is $target_version, expected $expected_target_version"
[ "$target_arch" = "arm64" ] || fail "target architecture is $target_arch, expected arm64"
case "$enable_optimization:$target_cpu" in
  0:generic|1:cortex-a76) ;;
  *) fail "unsupported Guitarix optimization target: optimization=$enable_optimization target_cpu=$target_cpu" ;;
esac

build_dependencies=(
  build-essential
  dpkg-dev
  gperf
  intltool
  libavahi-client-dev
  libavahi-glib-dev
  libavahi-gobject-dev
  libbluetooth-dev
  libboost-dev
  libboost-iostreams-dev
  libboost-thread-dev
  libcurl4-openssl-dev
  libeigen3-dev
  libfftw3-dev
  libgtk-3-dev
  libgtkmm-3.0-dev
  libjack-jackd2-dev
  liblilv-dev
  liblo-dev
  liblrdf0-dev
  libsndfile1-dev
  lv2-dev
  pkg-config
  python3
  sassc
)

packages_before="$build_work_root/packages-before"
if [ "$clean_build_deps" = "1" ]; then
  dpkg-query -W -f='${binary:Package}\t${Status}\n' 2>/dev/null |
    awk '$NF == "installed" { print $1 }' | LC_ALL=C sort -u > "$packages_before"
fi

printf '[artemis-build] installing one-time Guitarix package build dependencies\n'
apt-get update
apt-get install --no-install-recommends -y "${build_dependencies[@]}"

for command_name in dpkg-deb dpkg-shlibdeps g++ objdump readelf; do
  command -v "$command_name" >/dev/null 2>&1 ||
    fail "$command_name is required to build the Guitarix Debian package"
done

if [ -z "$build_jobs" ]; then
  build_jobs=8
fi
case "$build_jobs" in
  ''|*[!0-9]*) fail "invalid Guitarix build job count: $build_jobs" ;;
esac
[ "$build_jobs" -gt 0 ] || fail "invalid Guitarix build job count: $build_jobs"

cd "$source_dir"
configure_args=(
  --prefix=/usr
  --includeresampler
  --includeconvolver
  --no-desktop-update
  --no-faust
  --no-ldconfig
)
if [ "$enable_optimization" = "1" ]; then
  # Do not use Guitarix's --optimization auto-detection here. Under an
  # aarch64 QEMU chroot it reads the x86 build host's /proc/cpuinfo and can
  # emit an invalid x86 -march. An explicit CPU is reproducible on native and
  # emulated builders and lets the compiler schedule Eigen/NAM for the CM5.
  release_cxxflags="-O3 -DNDEBUG -mcpu=cortex-a76 -mtune=cortex-a76 -fomit-frame-pointer -fno-math-errno -fno-signed-zeros"
  configure_args+=("--cxxflags-release=$release_cxxflags")
else
  release_cxxflags="-O3 -DNDEBUG"
fi

grep -Fq -- '-DNAM_ENABLE_A2_FAST' "$source_dir/src/NAM/wscript" ||
  fail "NAM Core build does not enable NAM_ENABLE_A2_FAST"
grep -Fq -- '-DNAM_ENABLE_A2_FAST' "$source_dir/src/gx_head/wscript" ||
  fail "Guitarix host build does not enable NAM_ENABLE_A2_FAST"

rm -rf "$package_root" "$package_output"
./waf configure "${configure_args[@]}"
./waf build -v -j "$build_jobs" 2>&1 | tee "$build_log"
# Compiler warnings and Waf's later archive command also contain `a2_fast.cpp`.
# Select the actual verbose compiler invocation by requiring its standalone
# `-c` argument instead of taking the final filename match from the Waf log.
a2_compile_command="$(
  awk \
    -v source='a2_fast.cpp' \
    'index($0, source) && (index($0, "\047-c\047") || index($0, "\"-c\"") || $0 ~ /(^|[[:space:]])-c([[:space:]]|$)/) {
       command = $0
     }
     END { if (command != "") print command }' \
    "$build_log"
)"
if [ -z "$a2_compile_command" ]; then
  printf '[artemis-build] A2-related Waf log lines:\n' >&2
  grep -F 'a2_fast.cpp' "$build_log" | tail -n 12 >&2 || true
  fail "verbose Waf log did not contain the A2 fast-path compiler invocation"
fi
printf '%s\n' "$a2_compile_command" | grep -Fq -- '-DNAM_ENABLE_A2_FAST' ||
  fail "A2 fast-path compile command is missing NAM_ENABLE_A2_FAST"
printf '%s\n' "$a2_compile_command" | grep -Fq -- '-DNAM_SAMPLE_FLOAT' ||
  fail "A2 fast-path compile command is missing NAM_SAMPLE_FLOAT"
printf '%s\n' "$a2_compile_command" | grep -Fq -- '-Ofast' ||
  fail "A2 fast-path compile command is missing -Ofast"
if printf '%s\n' "$a2_compile_command" | grep -Fq -- '-DEIGEN_DONT_VECTORIZE'; then
  fail "A2 fast-path compile command explicitly disables Eigen vectorization"
fi
if [ "$enable_optimization" = "1" ]; then
  printf '%s\n' "$a2_compile_command" | grep -Fq -- '-mcpu=cortex-a76' ||
    fail "A2 fast-path compile command is missing -mcpu=cortex-a76"
  printf '%s\n' "$a2_compile_command" | grep -Fq -- '-mtune=cortex-a76' ||
    fail "A2 fast-path compile command is missing -mtune=cortex-a76"
fi

# Compile-time feature macros prove that the exact vendored Eigen headers see
# the intended AArch64 packet backend. Disassembly then proves both a standalone
# Eigen expression and the actual Waf-built A2 object contain vector FMA code.
eigen_probe_source="$build_work_root/eigen-vectorization-probe.cpp"
eigen_probe_object="$build_work_root/eigen-vectorization-probe.o"
eigen_probe_disassembly="$build_work_root/eigen-vectorization-probe.asm"
cat > "$eigen_probe_source" <<'EIGEN_PROBE'
#include <Eigen/Core>

#if !defined(__aarch64__)
#error "Artemis Guitarix packages require an AArch64 compiler"
#endif
#if !defined(__ARM_NEON)
#error "the compiler did not enable Advanced SIMD/NEON"
#endif
#if !defined(__ARM_FEATURE_FMA)
#error "the compiler did not enable fused multiply-add"
#endif
#if !defined(EIGEN_VECTORIZE)
#error "Eigen vectorization is disabled"
#endif
#if !defined(EIGEN_VECTORIZE_NEON)
#error "Eigen did not select its NEON packet backend"
#endif
#if defined(EIGEN_DONT_VECTORIZE)
#error "EIGEN_DONT_VECTORIZE is set"
#endif

static_assert(Eigen::internal::packet_traits<float>::Vectorizable,
              "Eigen float packets are not vectorizable");
static_assert(Eigen::internal::packet_traits<float>::size == 4,
              "AArch64 Eigen float packets must contain four lanes");

extern "C" __attribute__((noinline)) void
artemis_eigen_vectorization_probe(float* output, const float* weights, const float* input)
{
  using Matrix8 = Eigen::Matrix<float, 8, 8>;
  Eigen::Map<Matrix8> output_map(output);
  Eigen::Map<const Matrix8> weights_map(weights);
  Eigen::Map<const Matrix8> input_map(input);
  output_map.noalias() = weights_map * input_map;
}
EIGEN_PROBE

# release_cxxflags is intentionally word-split into compiler arguments.
# shellcheck disable=SC2086
g++ $release_cxxflags -Ofast -std=c++20 \
  -I"$source_dir/src/NAM/NeuralAmpModelerCore/Dependencies/eigen" \
  -c "$eigen_probe_source" -o "$eigen_probe_object"
objdump -d "$eigen_probe_object" > "$eigen_probe_disassembly"
grep -Eq '[[:space:]]fmla[[:space:]]' "$eigen_probe_disassembly" ||
  fail "Eigen NEON probe did not emit an AArch64 vector FMLA instruction"

mapfile -t a2_objects < <(
  find "$source_dir/build" -type f \
    \( -name 'a2_fast.cpp.*.o' -o -name 'a2_fast.cpp.o' \) \
    -print | LC_ALL=C sort
)
[ "${#a2_objects[@]}" -gt 0 ] ||
  fail "Waf build did not produce an A2 fast-path object"
a2_fmla_sites=0
for a2_object in "${a2_objects[@]}"; do
  a2_disassembly="$a2_object.asm"
  objdump -d "$a2_object" > "$a2_disassembly"
  object_fmla_sites="$(grep -Ec '[[:space:]]fmla[[:space:]]' "$a2_disassembly" || true)"
  [ "$object_fmla_sites" -gt 0 ] ||
    fail "A2 fast-path object does not contain an AArch64 vector FMLA instruction: $a2_object"
  a2_fmla_sites=$((a2_fmla_sites + object_fmla_sites))
done
./waf install --destdir="$package_root"

test -x "$package_root/usr/bin/guitarix" || fail "Waf did not stage /usr/bin/guitarix"
grep -aFq "$expected_version" "$package_root/usr/bin/guitarix" ||
  fail "staged Guitarix binary does not contain version $expected_version"
for rpc_method in jack_status jack_activate jack_deactivate; do
  grep -aFq "$rpc_method" "$package_root/usr/bin/guitarix" ||
    fail "staged Guitarix binary is missing required RPC method $rpc_method"
done

package_name="artemis-guitarix"
package_version="${expected_version}+artemis${package_revision}.g${source_commit:0:12}.${build_profile}"
install -d -m 0755 \
  "$package_root/DEBIAN" \
  "$package_root/etc/artemis" \
  "$package_root/usr/share/doc/$package_name"
install -m 0644 "$source_dir/COPYING" "$package_root/usr/share/doc/$package_name/copyright"

{
  cat "$source_metadata"
  printf 'target_id=%s\n' "$target_id"
  printf 'target_version=%s\n' "$target_version"
  printf 'target_arch=%s\n' "$target_arch"
  printf 'build_profile=%s\n' "$build_profile"
  printf 'optimization=%s\n' "$enable_optimization"
  printf 'target_cpu=%s\n' "$target_cpu"
  printf 'nam_a2_fast=1\n'
  printf 'a2_compile_verified=1\n'
  printf 'a2_ring_mirror=current-block\n'
  printf 'nam_runtime_identity=instantiated-dsp-v1\n'
  printf 'jack_gate_rpc=jack_status,jack_activate,jack_deactivate\n'
  printf 'eigen_vectorization=neon\n'
  printf 'eigen_float_packet_lanes=4\n'
  printf 'arm_fma=1\n'
  printf 'a2_neon_codegen_verified=1\n'
  printf 'a2_fmla_sites=%s\n' "$a2_fmla_sites"
  printf 'cxxflags_release=%s\n' "$release_cxxflags"
  printf 'package=%s\n' "$package_name"
  printf 'package_version=%s\n' "$package_version"
  printf 'configure_args='
  printf '%q ' "${configure_args[@]}"
  printf '\n'
} > "$package_root/usr/share/doc/$package_name/build-metadata"
chmod 0644 "$package_root/usr/share/doc/$package_name/build-metadata"

{
  printf 'version=%s\n' "$expected_version"
  printf 'source=src/guitarix\n'
  printf 'commit=%s\n' "$source_commit"
  printf 'target_id=%s\n' "$target_id"
  printf 'target_version=%s\n' "$target_version"
  printf 'target_arch=%s\n' "$target_arch"
  printf 'build_profile=%s\n' "$build_profile"
  printf 'optimization=%s\n' "$enable_optimization"
  printf 'target_cpu=%s\n' "$target_cpu"
  printf 'nam_a2_fast=1\n'
  printf 'a2_compile_verified=1\n'
  printf 'source_integration=%s\n' "$source_integration"
  printf 'a2_ring_mirror=current-block\n'
  printf 'nam_runtime_identity=instantiated-dsp-v1\n'
  printf 'jack_gate_rpc=jack_status,jack_activate,jack_deactivate\n'
  printf 'eigen_vectorization=neon\n'
  printf 'eigen_float_packet_lanes=4\n'
  printf 'arm_fma=1\n'
  printf 'a2_neon_codegen_verified=1\n'
  printf 'a2_fmla_sites=%s\n' "$a2_fmla_sites"
  printf 'cxxflags_release=%s\n' "$release_cxxflags"
  printf 'install=deb\n'
  printf 'package=%s\n' "$package_name"
  printf 'package_version=%s\n' "$package_version"
  printf 'configure_args='
  printf '%q ' "${configure_args[@]}"
  printf '\n'
} > "$package_root/etc/artemis/guitarix-source-version"
chmod 0644 "$package_root/etc/artemis/guitarix-source-version"

elf_files=()
while IFS= read -r -d '' candidate; do
  if readelf -h "$candidate" >/dev/null 2>&1; then
    elf_files+=("$candidate")
  fi
done < <(find "$package_root/usr/bin" "$package_root/usr/lib" -type f -print0 2>/dev/null)
[ "${#elf_files[@]}" -gt 0 ] || fail "no ELF files found in staged Guitarix package"

shlibs_output="$(
  dpkg-shlibdeps \
    --ignore-missing-info \
    --warnings=0 \
    -O \
    -l"$package_root/usr/lib" \
    "${elf_files[@]}"
)"
runtime_deps="$(printf '%s\n' "$shlibs_output" | sed -n 's/^shlibs:Depends=//p' | tail -n 1)"
[ -n "$runtime_deps" ] || fail "dpkg-shlibdeps did not produce runtime dependencies"

cat > "$package_root/DEBIAN/control" <<CONTROL
Package: $package_name
Version: $package_version
Section: sound
Priority: optional
Architecture: $target_arch
Maintainer: Trinity Labs Engineering
Depends: fonts-roboto, $runtime_deps
Provides: guitarix (= $expected_version)
Conflicts: guitarix, guitarix-common, guitarix-lv2, libgxw0, libgxw0t64, libgxwmm0, libgxwmm0t64
Replaces: guitarix, guitarix-common, guitarix-lv2, libgxw0, libgxw0t64, libgxwmm0, libgxwmm0t64
X-Artemis-Source-Version: $expected_version
X-Artemis-Source-Commit: $source_commit
X-Artemis-Target-ID: $target_id
X-Artemis-Target-Version: $target_version
X-Artemis-Build-Profile: $build_profile
X-Artemis-Optimization: $enable_optimization
X-Artemis-Target-CPU: $target_cpu
X-Artemis-NAM-A2-Fast: 1
X-Artemis-A2-Ring-Mirror: current-block
X-Artemis-NAM-Runtime-Identity: instantiated-dsp-v1
X-Artemis-JACK-Gate-RPC: jack_status,jack_activate,jack_deactivate
X-Artemis-Eigen-Vectorization: neon
X-Artemis-Source-Integration: $source_integration
Description: Artemis Guitarix $expected_version build
 Pinned Guitarix build with the complete standalone, library, resource, and
 plugin payload required by the Artemis audio runtime.
CONTROL
chmod 0644 "$package_root/DEBIAN/control"

cat > "$package_root/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if command -v ldconfig >/dev/null 2>&1; then
  ldconfig
fi
POSTINST
cat > "$package_root/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
if command -v ldconfig >/dev/null 2>&1; then
  ldconfig
fi
POSTRM
chmod 0755 "$package_root/DEBIAN/postinst" "$package_root/DEBIAN/postrm"

dpkg-deb --root-owner-group --build "$package_root" "$package_output"
test -s "$package_output" || fail "dpkg-deb did not create $package_output"
[ "$(dpkg-deb -f "$package_output" Package)" = "$package_name" ] ||
  fail "built package has the wrong package name"
[ "$(dpkg-deb -f "$package_output" Version)" = "$package_version" ] ||
  fail "built package has the wrong package version"

if [ "$clean_build_deps" = "1" ]; then
  packages_after="$build_work_root/packages-after"
  dpkg-query -W -f='${binary:Package}\t${Status}\n' 2>/dev/null |
    awk '$NF == "installed" { print $1 }' | LC_ALL=C sort -u > "$packages_after"
  mapfile -t introduced_packages < <(comm -13 "$packages_before" "$packages_after")
  if [ "${#introduced_packages[@]}" -gt 0 ]; then
    printf '[artemis-build] removing %s package(s) introduced solely for the Guitarix build\n' \
      "${#introduced_packages[@]}"
    apt-get purge -y "${introduced_packages[@]}"
  fi
fi
CHROOT_BUILD
chmod 0755 "$ROOT_DIR$CHROOT_SCRIPT"

log "building Guitarix $GUITARIX_VERSION Debian package for $TARGET_ID $TARGET_VERSION arm64"
"$CHROOT" "$ROOT_DIR" "$CHROOT_SCRIPT" \
  "$GUITARIX_VERSION" \
  "$GUITARIX_COMMIT" \
  "$BUILD_JOBS" \
  "$ENABLE_OPTIMIZATION" \
  "$BUILD_PROFILE" \
  "$PACKAGE_REVISION" \
  "$EXPECTED_TARGET_ID" \
  "$EXPECTED_TARGET_VERSION" \
  "$BUILD_WORK_ROOT" \
  "$CLEAN_BUILD_DEPS" \
  "$EFFECTIVE_TARGET_CPU"

[ -s "$ROOT_DIR$CHROOT_OUTPUT" ] || die "Guitarix package build did not produce $CHROOT_OUTPUT"
TEMP_OUTPUT="${OUTPUT_DEB}.tmp.$$"
TEMP_SHA="${OUTPUT_DEB}.sha256.tmp.$$"
rm -f "$TEMP_OUTPUT" "$TEMP_SHA"
install -m 0644 "$ROOT_DIR$CHROOT_OUTPUT" "$TEMP_OUTPUT"
PACKAGE_SHA256="$(sha256sum "$TEMP_OUTPUT" | awk '{print $1}')"
printf '%s  %s\n' "$PACKAGE_SHA256" "$(basename "$OUTPUT_DEB")" > "$TEMP_SHA"
chmod 0644 "$TEMP_SHA"
mv -f "$TEMP_OUTPUT" "$OUTPUT_DEB"
mv -f "$TEMP_SHA" "${OUTPUT_DEB}.sha256"

log "built Guitarix package $OUTPUT_DEB"
log "Guitarix package sha256 $PACKAGE_SHA256"
