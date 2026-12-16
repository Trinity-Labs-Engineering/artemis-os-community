#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
INSTALL_GUITARIX="$REPO_ROOT/build/scripts/install_guitarix.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-install-guitarix-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
SOURCE_DIR="$WORK_DIR/guitarix"
STUB_DIR="$WORK_DIR/bin"
CACHE_DIR="$WORK_DIR/cache with spaces"
CALL_LOG="$WORK_DIR/chroot-calls.log"
BUILDER_LOG="$WORK_DIR/builder-calls.log"
NO_ARTIFACTS_DIR="$WORK_DIR/no-artifacts"
mkdir -p "$ROOT_DIR/etc" "$ROOT_DIR/tmp" "$SOURCE_DIR/trunk" "$STUB_DIR" "$CACHE_DIR" "$NO_ARTIFACTS_DIR"

cat > "$ROOT_DIR/etc/os-release" <<'EOF'
ID=debian
VERSION_ID="13"
EOF
cat > "$SOURCE_DIR/trunk/wscript" <<'EOF'
VERSION='0.47.1'
EOF
git -C "$SOURCE_DIR" init -q
git -C "$SOURCE_DIR" add trunk/wscript
git -C "$SOURCE_DIR" \
  -c user.name='Artemis Test' \
  -c user.email='artemis-test@example.invalid' \
  commit -qm 'fixture source'
SOURCE_COMMIT="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
SHORT_COMMIT="${SOURCE_COMMIT:0:12}"
GUITARIX_SOURCE_INTEGRATION=nam-a2-runtime-v1

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod +x "$STUB_DIR/id"

write_package() {
  local path="$1"
  local architecture="${2:-arm64}"
  local source_commit="${3:-$SOURCE_COMMIT}"
  local source_version="${4:-0.47.1}"
  local build_profile="${5:-artemis-cm5-generic}"
  local optimization="${6:-0}"
  local target_cpu="${7:-generic}"

  mkdir -p "$(dirname "$path")"
  cat > "$path" <<EOF
Package: artemis-guitarix
Version: 0.47.1+artemis3.g$SHORT_COMMIT.$build_profile
Architecture: $architecture
X-Artemis-Source-Version: $source_version
X-Artemis-Source-Commit: $source_commit
X-Artemis-Target-ID: debian
X-Artemis-Target-Version: 13
X-Artemis-Build-Profile: $build_profile
X-Artemis-Optimization: $optimization
X-Artemis-Target-CPU: $target_cpu
X-Artemis-NAM-A2-Fast: 1
X-Artemis-A2-Ring-Mirror: current-block
X-Artemis-NAM-Runtime-Identity: instantiated-dsp-v1
X-Artemis-JACK-Gate-RPC: jack_status,jack_activate,jack_deactivate
X-Artemis-Eigen-Vectorization: neon
X-Artemis-Source-Integration: $GUITARIX_SOURCE_INTEGRATION
EOF
  printf '%s  %s\n' "$(sha256sum "$path" | awk '{print $1}')" "$(basename "$path")" > "${path}.sha256"
}

package_field() {
  local file="$1"
  local field="$2"
  sed -n "s/^${field}: //p" "$file" | head -n 1
}

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
script="$1"
shift
test "$script" = "/tmp/artemis-install-guitarix-package.sh"
expected_version="$1"
test "$expected_version" = "0.47.1"
expected_commit="$2"
test "$3" = "debian"
test "$4" = "13"
expected_profile="$5"
expected_optimization="$6"
expected_package_version="$7"
test "${#8}" = "64"
expected_target_cpu="$9"
expected_source_integration="${10}"
test "$expected_source_integration" = "nam-a2-runtime-v1"
test "$expected_package_version" = "0.47.1+artemis3.g${expected_commit:0:12}.${expected_profile}"
bash -n "$root_dir$script"

package="$root_dir/tmp/artemis-guitarix.deb"
test -f "$package"
field() {
  sed -n "s/^$1: //p" "$package" | head -n 1
}
test "$(field Package)" = "artemis-guitarix"
test "$(field Architecture)" = "arm64"
test "$(field X-Artemis-Source-Version)" = "$expected_version"
test "$(field X-Artemis-Source-Commit)" = "$expected_commit"
test "$(field X-Artemis-Target-ID)" = "debian"
test "$(field X-Artemis-Target-Version)" = "13"
test "$(field X-Artemis-Build-Profile)" = "$expected_profile"
test "$(field X-Artemis-Optimization)" = "$expected_optimization"
test "$(field X-Artemis-Target-CPU)" = "$expected_target_cpu"
test "$(field X-Artemis-NAM-A2-Fast)" = "1"
test "$(field X-Artemis-A2-Ring-Mirror)" = "current-block"
test "$(field X-Artemis-NAM-Runtime-Identity)" = "instantiated-dsp-v1"
test "$(field X-Artemis-JACK-Gate-RPC)" = "jack_status,jack_activate,jack_deactivate"
test "$(field X-Artemis-Eigen-Vectorization)" = "neon"
test "$(field X-Artemis-Source-Integration)" = "$expected_source_integration"

grep -qF 'dpkg-deb -f "$package_path"' "$root_dir$script"
grep -qF 'apt-get install --allow-downgrades --reinstall --no-install-recommends -y "$package_path"' "$root_dir$script"
grep -qF '/usr/bin/guitarix --nogui --version' "$root_dir$script"
grep -qF "ldd /usr/bin/guitarix" "$root_dir$script"
grep -qF "grep -Fq 'not found'" "$root_dir$script"

mkdir -p "$root_dir/usr/bin" "$root_dir/etc/artemis"
cat > "$root_dir/usr/bin/guitarix" <<'LAUNCHER'
#!/usr/bin/env sh
# Required RPC strings: jack_status jack_activate jack_deactivate
printf 'Guitarix version 0.47.1\n'
LAUNCHER
chmod +x "$root_dir/usr/bin/guitarix"
cat > "$root_dir/etc/artemis/guitarix-source-version" <<MARKER
version=0.47.1
source=src/guitarix
commit=$expected_commit
target_id=debian
target_version=13
target_arch=arm64
build_profile=$expected_profile
optimization=$expected_optimization
target_cpu=$expected_target_cpu
nam_a2_fast=1
a2_compile_verified=1
source_integration=$expected_source_integration
a2_ring_mirror=current-block
nam_runtime_identity=instantiated-dsp-v1
jack_gate_rpc=jack_status,jack_activate,jack_deactivate
eigen_vectorization=neon
eigen_float_packet_lanes=4
arm_fma=1
a2_neon_codegen_verified=1
a2_fmla_sites=84
cxxflags_release=-O3 -DNDEBUG$([ "$expected_optimization" = 1 ] && printf ' -mcpu=cortex-a76 -mtune=cortex-a76')
install=deb
package=artemis-guitarix
package_version=$expected_package_version
MARKER
printf '%s\n' "$package" >> "$ARTEMIS_TEST_CALL_LOG"
EOF
chmod +x "$CHROOT_STUB"

FAKE_BUILDER="$WORK_DIR/build_guitarix_package.sh"
cat > "$FAKE_BUILDER" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
output="$2"
test "${ARTEMIS_GUITARIX_CLEAN_BUILD_DEPS:-}" = "1"
test -f "$root_dir/etc/os-release"
commit="$(git -C "$ARTEMIS_GUITARIX_SOURCE" rev-parse HEAD)"
short_commit="${commit:0:12}"
mkdir -p "$(dirname "$output")"
cat > "$output" <<PACKAGE
Package: artemis-guitarix
Version: 0.47.1+artemis3.g$short_commit.artemis-cm5-generic
Architecture: arm64
X-Artemis-Source-Version: 0.47.1
X-Artemis-Source-Commit: $commit
X-Artemis-Target-ID: debian
X-Artemis-Target-Version: 13
X-Artemis-Build-Profile: artemis-cm5-generic
X-Artemis-Optimization: 0
X-Artemis-Target-CPU: generic
X-Artemis-NAM-A2-Fast: 1
X-Artemis-A2-Ring-Mirror: current-block
X-Artemis-NAM-Runtime-Identity: instantiated-dsp-v1
X-Artemis-JACK-Gate-RPC: jack_status,jack_activate,jack_deactivate
X-Artemis-Eigen-Vectorization: neon
X-Artemis-Source-Integration: nam-a2-runtime-v1
PACKAGE
printf '%s  %s\n' "$(sha256sum "$output" | awk '{print $1}')" "$(basename "$output")" > "${output}.sha256"
printf '%s\n' "$output" >> "$ARTEMIS_TEST_BUILDER_LOG"
EOF
chmod +x "$FAKE_BUILDER"

run_installer() {
  PATH="$STUB_DIR:$PATH" \
    ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
    ARTEMIS_GUITARIX_SOURCE="$SOURCE_DIR" \
    ARTEMIS_GUITARIX_OPTIMIZATION=0 \
    ARTEMIS_GUITARIX_ARTIFACTS_DIR="$NO_ARTIFACTS_DIR" \
    ARTEMIS_TEST_CALL_LOG="$CALL_LOG" \
    ARTEMIS_TEST_BUILDER_LOG="$BUILDER_LOG" \
    "$@"
}

EXPLICIT_PACKAGE="$WORK_DIR/explicit package.deb"
write_package "$EXPLICIT_PACKAGE"
run_installer \
  env ARTEMIS_GUITARIX_PACKAGE="$EXPLICIT_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"

grep -qF 'version=0.47.1' "$ROOT_DIR/etc/artemis/guitarix-source-version"
grep -qF 'source=src/guitarix' "$ROOT_DIR/etc/artemis/guitarix-source-version"
grep -qF "commit=$SOURCE_COMMIT" "$ROOT_DIR/etc/artemis/guitarix-source-version"
test ! -e "$ROOT_DIR/tmp/artemis-guitarix.deb"
test ! -e "$ROOT_DIR/tmp/artemis-install-guitarix-package.sh"

printf 'tampered\n' >> "$EXPLICIT_PACKAGE"
if run_installer \
  env ARTEMIS_GUITARIX_PACKAGE="$EXPLICIT_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/checksum.out" 2>&1; then
  printf 'checksum mismatch unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'SHA-256 mismatch' "$WORK_DIR/checksum.out"
write_package "$EXPLICIT_PACKAGE"

CACHED_PACKAGE="$CACHE_DIR/artemis-guitarix_0.47.1+artemis3.g${SHORT_COMMIT}.artemis-cm5-generic_arm64.deb"
write_package "$CACHED_PACKAGE"
run_installer \
  env ARTEMIS_GUITARIX_CACHE_DIR="$CACHE_DIR" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"

EMPTY_CACHE="$WORK_DIR/empty-cache"
mkdir -p "$EMPTY_CACHE"
if run_installer \
  env ARTEMIS_GUITARIX_CACHE_DIR="$EMPTY_CACHE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/missing.out" 2>&1; then
  printf 'missing package unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'no reusable Guitarix package matched' "$WORK_DIR/missing.out"
grep -qF 'ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1' "$WORK_DIR/missing.out"

if run_installer \
  env ARTEMIS_GUITARIX_CACHE_DIR= \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/cache-disabled.out" 2>&1; then
  printf 'disabled cache without a package unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'no reusable Guitarix package matched' "$WORK_DIR/cache-disabled.out"

TEAM_ARTIFACTS_DIR="$WORK_DIR/team-artifacts/debian13/arm64"
TEAM_ARTIFACT="$TEAM_ARTIFACTS_DIR/artemis-guitarix_0.47.1+artemis3.g${SHORT_COMMIT}.artemis-cm5-generic_arm64.deb"
write_package "$TEAM_ARTIFACT"
run_installer \
  env \
    ARTEMIS_GUITARIX_ARTIFACTS_DIR="$WORK_DIR/team-artifacts" \
    ARTEMIS_GUITARIX_CACHE_DIR="$EMPTY_CACHE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"

if run_installer \
  env \
    ARTEMIS_GUITARIX_ARTIFACTS_DIR="$WORK_DIR/team-artifacts" \
    ARTEMIS_GUITARIX_CACHE_DIR="$CACHE_DIR" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/ambiguous.out" 2>&1; then
  printf 'ambiguous package discovery unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'multiple Guitarix packages match' "$WORK_DIR/ambiguous.out"
grep -qF 'ARTEMIS_GUITARIX_PACKAGE' "$WORK_DIR/ambiguous.out"

BAD_ARCH_PACKAGE="$WORK_DIR/bad-architecture.deb"
write_package "$BAD_ARCH_PACKAGE" amd64
if run_installer \
  env ARTEMIS_GUITARIX_PACKAGE="$BAD_ARCH_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/architecture.out" 2>&1; then
  printf 'wrong-architecture package unexpectedly succeeded\n' >&2
  exit 1
fi

BAD_COMMIT_PACKAGE="$WORK_DIR/bad-commit.deb"
write_package "$BAD_COMMIT_PACKAGE" arm64 0000000000000000000000000000000000000000
if run_installer \
  env ARTEMIS_GUITARIX_PACKAGE="$BAD_COMMIT_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/commit.out" 2>&1; then
  printf 'wrong-commit package unexpectedly succeeded\n' >&2
  exit 1
fi

BAD_VERSION_PACKAGE="$WORK_DIR/bad-version.deb"
write_package "$BAD_VERSION_PACKAGE" arm64 "$SOURCE_COMMIT" 0.46.0
if run_installer \
  env ARTEMIS_GUITARIX_PACKAGE="$BAD_VERSION_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/version.out" 2>&1; then
  printf 'wrong-version package unexpectedly succeeded\n' >&2
  exit 1
fi

MISSING_RPC_PACKAGE="$WORK_DIR/missing-rpc.deb"
write_package "$MISSING_RPC_PACKAGE"
sed -i '/^X-Artemis-JACK-Gate-RPC:/d' "$MISSING_RPC_PACKAGE"
printf '%s  %s\n' "$(sha256sum "$MISSING_RPC_PACKAGE" | awk '{print $1}')" \
  "$(basename "$MISSING_RPC_PACKAGE")" > "${MISSING_RPC_PACKAGE}.sha256"
if run_installer \
  env ARTEMIS_GUITARIX_PACKAGE="$MISSING_RPC_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/missing-rpc.out" 2>&1; then
  printf 'package without JACK gate RPC contract unexpectedly succeeded\n' >&2
  exit 1
fi

SOURCE_BUILD_CACHE="$WORK_DIR/source-build-cache"
run_installer \
  env \
    ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1 \
    ARTEMIS_GUITARIX_CACHE_DIR="$SOURCE_BUILD_CACHE" \
    ARTEMIS_GUITARIX_PACKAGE_BUILDER="$FAKE_BUILDER" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"
BUILT_PACKAGE="$SOURCE_BUILD_CACHE/artemis-guitarix_0.47.1+artemis3.g${SHORT_COMMIT}.artemis-cm5-generic_arm64.deb"
test -f "$BUILT_PACKAGE"
test -f "${BUILT_PACKAGE}.sha256"
grep -qF "$BUILT_PACKAGE" "$BUILDER_LOG"

if run_installer \
  env \
    ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1 \
    ARTEMIS_GUITARIX_PACKAGE="$EXPLICIT_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR" >"$WORK_DIR/conflict.out" 2>&1; then
  printf 'conflicting package options unexpectedly succeeded\n' >&2
  exit 1
fi
grep -qF 'cannot be used together' "$WORK_DIR/conflict.out"

OPTIMIZED_PACKAGE="$WORK_DIR/artemis-guitarix_0.47.1+artemis3.g${SHORT_COMMIT}.artemis-cm5-cortex-a76_arm64.deb"
write_package \
  "$OPTIMIZED_PACKAGE" \
  arm64 \
  "$SOURCE_COMMIT" \
  0.47.1 \
  artemis-cm5-cortex-a76 \
  1 \
  cortex-a76
run_installer \
  env \
    ARTEMIS_GUITARIX_OPTIMIZATION=1 \
    ARTEMIS_GUITARIX_PACKAGE="$OPTIMIZED_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"
grep -qxF 'build_profile=artemis-cm5-cortex-a76' "$ROOT_DIR/etc/artemis/guitarix-source-version"
grep -qxF 'target_cpu=cortex-a76' "$ROOT_DIR/etc/artemis/guitarix-source-version"
grep -qF -- '-mcpu=cortex-a76' "$ROOT_DIR/etc/artemis/guitarix-source-version"

printf 'dirty\n' > "$SOURCE_DIR/uncommitted-change"
run_installer \
  env \
    ARTEMIS_GUITARIX_COMMIT="$SOURCE_COMMIT" \
    ARTEMIS_GUITARIX_PACKAGE="$EXPLICIT_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"

NO_SOURCE_DIR="$WORK_DIR/dematerialized-guitarix"
mkdir -p "$NO_SOURCE_DIR"
run_installer \
  env \
    ARTEMIS_GUITARIX_SOURCE="$NO_SOURCE_DIR" \
    ARTEMIS_GUITARIX_COMMIT="$SOURCE_COMMIT" \
    ARTEMIS_GUITARIX_PACKAGE="$EXPLICIT_PACKAGE" \
  "$INSTALL_GUITARIX" "$ROOT_DIR"

test "$(wc -l < "$CALL_LOG")" -eq 7
printf 'install_guitarix package fixture tests passed\n'
