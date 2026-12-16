#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: install_guitarix.sh ROOT_DIR

Installs a verified, pinned Guitarix Debian package into a mounted image. The
normal path reuses an existing package; source compilation is explicit and
produces the same reusable package before installing it.

Optional:
  ARTEMIS_GUITARIX_PACKAGE=PATH      Explicit .deb to install
  ARTEMIS_GUITARIX_COMMIT=SHA        Locked source commit represented by the
                                     package; required without source unless
                                     it can be read from an explicit package
  ARTEMIS_GUITARIX_ARTIFACTS_DIR=PATH
                                     Team artifact directory, default:
                                     <repo>/build/artifacts/guitarix
  ARTEMIS_GUITARIX_CACHE_DIR=PATH    Package cache, default:
                                     <repo>/build/cache/guitarix
  ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1
                                     Build a package into the cache first
  ARTEMIS_GUITARIX_SOURCE=PATH       Guitarix checkout, default:
                                     <repo>/src/guitarix
  ARTEMIS_GUITARIX_VERSION=VER       Expected source version, default: 0.47.1
  ARTEMIS_GUITARIX_BUILD_JOBS=N      Parallel waf build jobs, default: 8
  ARTEMIS_GUITARIX_OPTIMIZATION=0    Select the portable ARM64 fallback instead
                                     of the default CM5 Cortex-A76 package
  ARTEMIS_GUITARIX_TARGET_CPU=CPU    Optimized target CPU, default: cortex-a76
  ARTEMIS_GUITARIX_BUILD_PROFILE=ID  Expected artifact build profile
  ARTEMIS_GUITARIX_SOURCE_INTEGRATION=ID
                                     Expected source-native capability contract,
                                     default: nam-a2-runtime-v1
  ARTEMIS_GUITARIX_PACKAGE_REVISION=N
                                     Package revision, default: 3
  ARTEMIS_GUITARIX_PACKAGE_SHA256=H  Expected SHA-256 instead of a sidecar
  ARTEMIS_GUITARIX_TARGET_ID=ID      Required target OS ID, default: debian
  ARTEMIS_GUITARIX_TARGET_VERSION=V  Required target VERSION_ID, default: 13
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

is_sha256() {
  local value="$1"
  [ "${#value}" -eq 64 ] || return 1
  case "$value" in
    *[!0-9a-fA-F]*) return 1 ;;
  esac
}

is_git_commit() {
  local value="$1"
  [ "${#value}" -eq 40 ] || return 1
  case "$value" in
    *[!0-9a-fA-F]*) return 1 ;;
  esac
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root
require_cmd dpkg-deb
require_cmd find
require_cmd git
require_cmd sha256sum

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
PACKAGE_BUILDER="${ARTEMIS_GUITARIX_PACKAGE_BUILDER:-$SCRIPT_DIR/build_guitarix_package.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
GUITARIX_SOURCE="${ARTEMIS_GUITARIX_SOURCE:-$REPO_ROOT/src/guitarix}"
EXPECTED_VERSION="${ARTEMIS_GUITARIX_VERSION:-0.47.1}"
EXPECTED_COMMIT="${ARTEMIS_GUITARIX_COMMIT:-}"
BUILD_FROM_SOURCE="${ARTEMIS_GUITARIX_BUILD_FROM_SOURCE:-0}"
ENABLE_OPTIMIZATION="${ARTEMIS_GUITARIX_OPTIMIZATION:-1}"
TARGET_CPU="${ARTEMIS_GUITARIX_TARGET_CPU:-cortex-a76}"
PACKAGE_REVISION="${ARTEMIS_GUITARIX_PACKAGE_REVISION:-3}"
EXPECTED_TARGET_ID="${ARTEMIS_GUITARIX_TARGET_ID:-debian}"
EXPECTED_TARGET_VERSION="${ARTEMIS_GUITARIX_TARGET_VERSION:-13}"
if [ "${ARTEMIS_GUITARIX_CACHE_DIR+x}" = "x" ]; then
  CACHE_DIR="$ARTEMIS_GUITARIX_CACHE_DIR"
else
  CACHE_DIR="$REPO_ROOT/build/cache/guitarix"
fi
ARTIFACTS_DIR="${ARTEMIS_GUITARIX_ARTIFACTS_DIR:-$REPO_ROOT/build/artifacts/guitarix}"
EXPLICIT_PACKAGE="${ARTEMIS_GUITARIX_PACKAGE:-}"
EXPLICIT_SHA256="${ARTEMIS_GUITARIX_PACKAGE_SHA256:-}"
SOURCE_INTEGRATION="${ARTEMIS_GUITARIX_SOURCE_INTEGRATION:-nam-a2-runtime-v1}"
STAGED_PACKAGE="/tmp/artemis-guitarix.deb"
CHROOT_SCRIPT="/tmp/artemis-install-guitarix-package.sh"
TEMP_PACKAGE_DIR=""

case "$BUILD_FROM_SOURCE" in
  0|1) ;;
  *) die "ARTEMIS_GUITARIX_BUILD_FROM_SOURCE must be 0 or 1" ;;
esac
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
[ -f "$ROOT_DIR/etc/os-release" ] || die "target os-release not found: $ROOT_DIR/etc/os-release"
validate_uint "$PACKAGE_REVISION" "ARTEMIS_GUITARIX_PACKAGE_REVISION"
validate_identifier "$EXPECTED_VERSION" "ARTEMIS_GUITARIX_VERSION"
validate_identifier "$BUILD_PROFILE" "ARTEMIS_GUITARIX_BUILD_PROFILE"
validate_identifier "$EFFECTIVE_TARGET_CPU" "ARTEMIS_GUITARIX_TARGET_CPU"
validate_identifier "$EXPECTED_TARGET_ID" "ARTEMIS_GUITARIX_TARGET_ID"
validate_identifier "$EXPECTED_TARGET_VERSION" "ARTEMIS_GUITARIX_TARGET_VERSION"
validate_identifier "$SOURCE_INTEGRATION" "ARTEMIS_GUITARIX_SOURCE_INTEGRATION"

if [ "$BUILD_FROM_SOURCE" = "1" ] && [ -n "$EXPLICIT_PACKAGE" ]; then
  die "ARTEMIS_GUITARIX_PACKAGE and ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1 cannot be used together"
fi

GUITARIX_SOURCE_AVAILABLE=0
if [ -f "$GUITARIX_SOURCE/trunk/wscript" ] &&
   git -C "$GUITARIX_SOURCE" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  GUITARIX_SOURCE_AVAILABLE=1
fi

if [ "$BUILD_FROM_SOURCE" = "1" ]; then
  [ "$GUITARIX_SOURCE_AVAILABLE" = "1" ] ||
    die "missing Guitarix source path trunk/wscript; materialize the source before requesting a source build"
  GUITARIX_VERSION="$(source_version "$GUITARIX_SOURCE")"
  [ -n "$GUITARIX_VERSION" ] ||
    die "could not read Guitarix VERSION from $GUITARIX_SOURCE/trunk/wscript"
  [ "$GUITARIX_VERSION" = "$EXPECTED_VERSION" ] ||
    die "Guitarix source version is $GUITARIX_VERSION, expected $EXPECTED_VERSION"
  GUITARIX_SOURCE_COMMIT="$(git -C "$GUITARIX_SOURCE" rev-parse HEAD 2>/dev/null || true)"
  [ -n "$GUITARIX_SOURCE_COMMIT" ] ||
    die "could not determine Guitarix source commit at $GUITARIX_SOURCE"
  if [ -n "$(git -C "$GUITARIX_SOURCE" status --porcelain --ignore-submodules=none 2>/dev/null)" ]; then
    die "Guitarix source tree or one of its submodules is dirty; commit or stash changes before building the package"
  fi
  if [ -n "$EXPECTED_COMMIT" ] &&
     [ "${EXPECTED_COMMIT,,}" != "${GUITARIX_SOURCE_COMMIT,,}" ]; then
    die "Guitarix source commit $GUITARIX_SOURCE_COMMIT does not match expected commit $EXPECTED_COMMIT"
  fi
  EXPECTED_COMMIT="$GUITARIX_SOURCE_COMMIT"
elif [ -z "$EXPECTED_COMMIT" ] && [ "$GUITARIX_SOURCE_AVAILABLE" = "1" ]; then
  EXPECTED_COMMIT="$(git -C "$GUITARIX_SOURCE" rev-parse HEAD 2>/dev/null || true)"
elif [ -z "$EXPECTED_COMMIT" ] && [ -n "$EXPLICIT_PACKAGE" ]; then
  [ -f "$EXPLICIT_PACKAGE" ] || die "Guitarix package not found: $EXPLICIT_PACKAGE"
  EXPECTED_COMMIT="$(dpkg-deb -f "$EXPLICIT_PACKAGE" X-Artemis-Source-Commit 2>/dev/null || true)"
fi

is_git_commit "$EXPECTED_COMMIT" ||
  die "ARTEMIS_GUITARIX_COMMIT must be a 40-character Git commit when Guitarix source is not materialized"
GUITARIX_COMMIT="${EXPECTED_COMMIT,,}"
GUITARIX_SHORT_COMMIT="${GUITARIX_COMMIT:0:12}"

TARGET_ID="$(os_release_value "$ROOT_DIR/etc/os-release" ID)"
TARGET_VERSION="$(os_release_value "$ROOT_DIR/etc/os-release" VERSION_ID)"
[ "$TARGET_ID" = "$EXPECTED_TARGET_ID" ] ||
  die "Guitarix package target OS is $TARGET_ID, expected $EXPECTED_TARGET_ID"
[ "$TARGET_VERSION" = "$EXPECTED_TARGET_VERSION" ] ||
  die "Guitarix package target VERSION_ID is $TARGET_VERSION, expected $EXPECTED_TARGET_VERSION"

EXPECTED_PACKAGE_VERSION="${EXPECTED_VERSION}+artemis${PACKAGE_REVISION}.g${GUITARIX_SHORT_COMMIT}.${BUILD_PROFILE}"
EXPECTED_PACKAGE_BASENAME="artemis-guitarix_${EXPECTED_PACKAGE_VERSION}_arm64.deb"

cleanup() {
  rm -f "$ROOT_DIR$STAGED_PACKAGE" "$ROOT_DIR$CHROOT_SCRIPT"
  if [ -n "$TEMP_PACKAGE_DIR" ]; then
    rm -rf "$TEMP_PACKAGE_DIR"
  fi
}
trap cleanup EXIT

if [ -n "$EXPLICIT_PACKAGE" ]; then
  PACKAGE_PATH="$EXPLICIT_PACKAGE"
  if [[ "$PACKAGE_PATH" != /* ]]; then
    PACKAGE_PATH="$(pwd -P)/$PACKAGE_PATH"
  fi
elif [ "$BUILD_FROM_SOURCE" = "1" ] && [ -n "$CACHE_DIR" ]; then
  if [[ "$CACHE_DIR" != /* ]]; then
    CACHE_DIR="$(pwd -P)/$CACHE_DIR"
  fi
  PACKAGE_PATH="$CACHE_DIR/$EXPECTED_PACKAGE_BASENAME"
elif [ "$BUILD_FROM_SOURCE" = "1" ]; then
  TEMP_PACKAGE_DIR="$(mktemp -d /tmp/artemis-guitarix-package.XXXXXX)"
  PACKAGE_PATH="$TEMP_PACKAGE_DIR/$EXPECTED_PACKAGE_BASENAME"
else
  SEARCH_DIRS=()
  if [ -n "$ARTIFACTS_DIR" ]; then
    if [[ "$ARTIFACTS_DIR" != /* ]]; then
      ARTIFACTS_DIR="$(pwd -P)/$ARTIFACTS_DIR"
    fi
    SEARCH_DIRS+=("$ARTIFACTS_DIR")
  fi
  if [ -n "$CACHE_DIR" ]; then
    if [[ "$CACHE_DIR" != /* ]]; then
      CACHE_DIR="$(pwd -P)/$CACHE_DIR"
    fi
    SEARCH_DIRS+=("$CACHE_DIR")
  fi

  PACKAGE_CANDIDATES=()
  declare -A PACKAGE_CANDIDATE_SEEN=()
  for search_dir in "${SEARCH_DIRS[@]}"; do
    [ -d "$search_dir" ] || continue
    while IFS= read -r -d '' candidate; do
      if [ -z "${PACKAGE_CANDIDATE_SEEN[$candidate]+x}" ]; then
        PACKAGE_CANDIDATE_SEEN["$candidate"]=1
        PACKAGE_CANDIDATES+=("$candidate")
      fi
    done < <(find "$search_dir" -maxdepth 3 -type f -name "$EXPECTED_PACKAGE_BASENAME" -print0)
  done

  case "${#PACKAGE_CANDIDATES[@]}" in
    0)
      die "no reusable Guitarix package matched version $EXPECTED_VERSION commit $GUITARIX_SHORT_COMMIT profile $BUILD_PROFILE in ${SEARCH_DIRS[*]:-(no package directories enabled)}; provide ARTEMIS_GUITARIX_PACKAGE or explicitly set ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1"
      ;;
    1)
      PACKAGE_PATH="${PACKAGE_CANDIDATES[0]}"
      ;;
    *)
      printf '[artemis-build] error: multiple Guitarix packages match version %s commit %s profile %s:\n' \
        "$EXPECTED_VERSION" "$GUITARIX_SHORT_COMMIT" "$BUILD_PROFILE" >&2
      printf '  %s\n' "${PACKAGE_CANDIDATES[@]}" >&2
      die "remove the ambiguity or select one package with ARTEMIS_GUITARIX_PACKAGE"
      ;;
  esac
fi

if [ "$BUILD_FROM_SOURCE" = "1" ]; then
  [ -x "$PACKAGE_BUILDER" ] || die "Guitarix package builder is not executable: $PACKAGE_BUILDER"
  log "building reusable Guitarix $EXPECTED_VERSION package from source"
  ARTEMIS_GUITARIX_CLEAN_BUILD_DEPS=1 \
    "$PACKAGE_BUILDER" "$ROOT_DIR" "$PACKAGE_PATH"
fi

[ -f "$PACKAGE_PATH" ] || {
  if [ -n "$EXPLICIT_PACKAGE" ]; then
    die "Guitarix package not found: $PACKAGE_PATH"
  fi
  die "Guitarix package builder did not produce $PACKAGE_PATH"
}

if [ -n "$EXPLICIT_SHA256" ]; then
  EXPECTED_SHA256="$EXPLICIT_SHA256"
else
  SHA_SIDECAR="${PACKAGE_PATH}.sha256"
  [ -f "$SHA_SIDECAR" ] ||
    die "Guitarix package checksum sidecar not found: $SHA_SIDECAR"
  read -r EXPECTED_SHA256 _ < "$SHA_SIDECAR" || true
fi
is_sha256 "$EXPECTED_SHA256" || die "invalid Guitarix package SHA-256: $EXPECTED_SHA256"
EXPECTED_SHA256="${EXPECTED_SHA256,,}"
ACTUAL_SHA256="$(sha256sum "$PACKAGE_PATH" | awk '{print $1}')"
[ "$ACTUAL_SHA256" = "$EXPECTED_SHA256" ] ||
  die "Guitarix package SHA-256 mismatch for $PACKAGE_PATH: expected $EXPECTED_SHA256, got $ACTUAL_SHA256"

log "staging verified Guitarix package $(basename "$PACKAGE_PATH")"
install -m 0644 "$PACKAGE_PATH" "$ROOT_DIR$STAGED_PACKAGE"
STAGED_SHA256="$(sha256sum "$ROOT_DIR$STAGED_PACKAGE" | awk '{print $1}')"
[ "$STAGED_SHA256" = "$ACTUAL_SHA256" ] ||
  die "staged Guitarix package checksum changed while copying: expected $ACTUAL_SHA256, got $STAGED_SHA256"

cat > "$ROOT_DIR$CHROOT_SCRIPT" <<'CHROOT_INSTALL'
#!/usr/bin/env bash
set -euo pipefail

package_path="/tmp/artemis-guitarix.deb"
expected_version="$1"
expected_commit="$2"
expected_target_id="$3"
expected_target_version="$4"
expected_build_profile="$5"
expected_optimization="$6"
expected_package_version="$7"
artifact_sha256="$8"
expected_target_cpu="$9"
expected_source_integration="${10}"

fail() {
  printf '[artemis-build] error: %s\n' "$*" >&2
  exit 1
}

package_field() {
  dpkg-deb -f "$package_path" "$1" 2>/dev/null || true
}

for command_name in apt-get dpkg dpkg-deb dpkg-query ldd; do
  command -v "$command_name" >/dev/null 2>&1 ||
    fail "$command_name is required to install the Guitarix package"
done

target_arch="$(dpkg --print-architecture)"
[ "$target_arch" = "arm64" ] || fail "target architecture is $target_arch, expected arm64"
[ "$(package_field Package)" = "artemis-guitarix" ] ||
  fail "package name is not artemis-guitarix"
[ "$(package_field Architecture)" = "$target_arch" ] ||
  fail "package architecture does not match target $target_arch"
[ "$(package_field X-Artemis-Source-Version)" = "$expected_version" ] ||
  fail "package source version does not match $expected_version"
[ "$(package_field X-Artemis-Source-Commit)" = "$expected_commit" ] ||
  fail "package source commit does not match $expected_commit"
[ "$(package_field X-Artemis-Target-ID)" = "$expected_target_id" ] ||
  fail "package target OS does not match $expected_target_id"
[ "$(package_field X-Artemis-Target-Version)" = "$expected_target_version" ] ||
  fail "package target VERSION_ID does not match $expected_target_version"
[ "$(package_field X-Artemis-Build-Profile)" = "$expected_build_profile" ] ||
  fail "package build profile does not match $expected_build_profile"
[ "$(package_field X-Artemis-Optimization)" = "$expected_optimization" ] ||
  fail "package optimization setting does not match $expected_optimization"
[ "$(package_field X-Artemis-Target-CPU)" = "$expected_target_cpu" ] ||
  fail "package target CPU does not match $expected_target_cpu"
[ "$(package_field X-Artemis-NAM-A2-Fast)" = "1" ] ||
  fail "package does not prove NAM_ENABLE_A2_FAST was compiled"
[ "$(package_field X-Artemis-A2-Ring-Mirror)" = "current-block" ] ||
  fail "package does not contain the bounded A2 ring-mirror fix"
[ "$(package_field X-Artemis-NAM-Runtime-Identity)" = "instantiated-dsp-v1" ] ||
  fail "package does not contain authoritative NAM runtime identity telemetry"
[ "$(package_field X-Artemis-JACK-Gate-RPC)" = "jack_status,jack_activate,jack_deactivate" ] ||
  fail "package does not contain the required Guitarix JACK gate RPC contract"
[ "$(package_field X-Artemis-Eigen-Vectorization)" = "neon" ] ||
  fail "package does not prove Eigen NEON vectorization"
[ "$(package_field X-Artemis-Source-Integration)" = "$expected_source_integration" ] ||
  fail "package Guitarix source integration does not match this Artemis source tree"

package_version="$(package_field Version)"
[ "$package_version" = "$expected_package_version" ] ||
  fail "package version $package_version does not match $expected_package_version"

apt-get install --allow-downgrades --reinstall --no-install-recommends -y "$package_path"
[ "$(dpkg-query -W -f='${Version}' artemis-guitarix 2>/dev/null)" = "$package_version" ] ||
  fail "installed Guitarix package version does not match $package_version"
test -x /usr/bin/guitarix || fail "/usr/bin/guitarix is not executable after package install"

if ! version_output="$(/usr/bin/guitarix --nogui --version 2>&1)"; then
  printf '%s\n' "$version_output" >&2
  fail "guitarix --version failed after package install"
fi
printf '%s\n' "$version_output" | grep -Fq "$expected_version" ||
  fail "guitarix --version did not report $expected_version"
for rpc_method in jack_status jack_activate jack_deactivate; do
  grep -aFq "$rpc_method" /usr/bin/guitarix ||
    fail "/usr/bin/guitarix is missing required RPC method $rpc_method"
done
ldd_output="$(ldd /usr/bin/guitarix 2>&1)" || {
  printf '%s\n' "$ldd_output" >&2
  fail "ldd failed for /usr/bin/guitarix"
}
if printf '%s\n' "$ldd_output" | grep -Fq 'not found'; then
  printf '%s\n' "$ldd_output" >&2
  fail "Guitarix has unresolved shared-library dependencies"
fi

marker=/etc/artemis/guitarix-source-version
test -f "$marker" || fail "$marker is missing after package install"
grep -qxF "version=$expected_version" "$marker" || fail "$marker has the wrong version"
grep -qxF 'source=src/guitarix' "$marker" || fail "$marker has the wrong source"
grep -qxF "commit=$expected_commit" "$marker" || fail "$marker has the wrong source commit"
grep -qxF "target_id=$expected_target_id" "$marker" || fail "$marker has the wrong target OS"
grep -qxF "target_version=$expected_target_version" "$marker" || fail "$marker has the wrong target version"
grep -qxF 'target_arch=arm64' "$marker" || fail "$marker has the wrong target architecture"
grep -qxF "build_profile=$expected_build_profile" "$marker" || fail "$marker has the wrong build profile"
grep -qxF "optimization=$expected_optimization" "$marker" || fail "$marker has the wrong optimization setting"
grep -qxF "target_cpu=$expected_target_cpu" "$marker" || fail "$marker has the wrong target CPU"
grep -qxF 'nam_a2_fast=1' "$marker" || fail "$marker does not prove NAM_ENABLE_A2_FAST was compiled"
grep -qxF 'a2_compile_verified=1' "$marker" || fail "$marker does not contain the verified A2 compile result"
grep -qxF "source_integration=$expected_source_integration" "$marker" ||
  fail "$marker has the wrong Guitarix source integration"
grep -qxF 'a2_ring_mirror=current-block' "$marker" || fail "$marker is missing the bounded A2 ring-mirror fix"
grep -qxF 'nam_runtime_identity=instantiated-dsp-v1' "$marker" || fail "$marker is missing NAM runtime identity telemetry"
grep -qxF 'jack_gate_rpc=jack_status,jack_activate,jack_deactivate' "$marker" || fail "$marker does not declare the JACK gate RPC contract"
grep -qxF 'eigen_vectorization=neon' "$marker" || fail "$marker does not prove Eigen NEON vectorization"
grep -qxF 'eigen_float_packet_lanes=4' "$marker" || fail "$marker has the wrong Eigen float packet width"
grep -qxF 'arm_fma=1' "$marker" || fail "$marker does not prove ARM FMA support"
grep -qxF 'a2_neon_codegen_verified=1' "$marker" || fail "$marker does not prove A2 NEON code generation"
a2_fmla_sites="$(sed -n 's/^a2_fmla_sites=//p' "$marker" | tail -n 1)"
case "$a2_fmla_sites" in
  ''|*[!0-9]*) fail "$marker has an invalid A2 vector-FMA site count" ;;
esac
[ "$a2_fmla_sites" -gt 0 ] || fail "$marker reports no A2 vector-FMA instructions"
grep -qF -- '-mcpu=cortex-a76' "$marker" || {
  [ "$expected_optimization" = "0" ] || fail "$marker is missing the Cortex-A76 compiler flag"
}
grep -qxF 'install=deb' "$marker" || fail "$marker does not identify a Debian package install"
grep -qxF 'package=artemis-guitarix' "$marker" || fail "$marker has the wrong package name"
grep -qxF "package_version=$expected_package_version" "$marker" || fail "$marker has the wrong package version"

install -d -m 0755 /etc/artemis
printf '%s  %s\n' "$artifact_sha256" "$(basename "$package_path")" > /etc/artemis/guitarix-package.sha256
chmod 0644 /etc/artemis/guitarix-package.sha256
CHROOT_INSTALL
chmod 0755 "$ROOT_DIR$CHROOT_SCRIPT"

log "installing Guitarix $EXPECTED_VERSION from verified Debian package"
"$CHROOT" "$ROOT_DIR" "$CHROOT_SCRIPT" \
  "$EXPECTED_VERSION" \
  "$GUITARIX_COMMIT" \
  "$EXPECTED_TARGET_ID" \
  "$EXPECTED_TARGET_VERSION" \
  "$BUILD_PROFILE" \
  "$ENABLE_OPTIMIZATION" \
  "$EXPECTED_PACKAGE_VERSION" \
  "$ACTUAL_SHA256" \
  "$EFFECTIVE_TARGET_CPU" \
  "$SOURCE_INTEGRATION"

log "installed Guitarix $EXPECTED_VERSION package from source commit $GUITARIX_SHORT_COMMIT"
