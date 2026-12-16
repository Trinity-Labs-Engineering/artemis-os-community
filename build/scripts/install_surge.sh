#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

[ "${1:-}" != --help ] || { printf 'Usage: install_surge.sh ROOT_DIR\n'; exit 0; }
[ "$#" -eq 1 ] || exit 2
require_root
require_cmd dpkg-deb
require_cmd git
require_cmd sha256sum

is_git_commit() {
  local value="$1"
  [ "${#value}" -eq 40 ] || return 1
  case "$value" in
    *[!0-9a-fA-F]*) return 1 ;;
  esac
}

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
SOURCE="${ARTEMIS_SURGE_SOURCE:-$REPO_ROOT/src/groovebox/third_party/surge-xt}"
VERSION="${ARTEMIS_SURGE_VERSION:-1.3.4}"
REVISION="${ARTEMIS_SURGE_PACKAGE_REVISION:-1}"
PROFILE="${ARTEMIS_SURGE_BUILD_PROFILE:-artemis-cm5-cortex-a76}"
EXPECTED_COMMIT="${ARTEMIS_SURGE_COMMIT:-}"
BUILD_FROM_SOURCE="${ARTEMIS_SURGE_BUILD_FROM_SOURCE:-0}"
MAX_MIB="${ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB:-600}"
OPTIONAL="${ARTEMIS_SURGE_OPTIONAL:-1}"
BUILDER="${ARTEMIS_SURGE_PACKAGE_BUILDER:-$SCRIPT_DIR/build_surge_package.sh}"
CACHE_DIR="${ARTEMIS_SURGE_CACHE_DIR:-$REPO_ROOT/build/cache/surge}"
EXPLICIT="${ARTEMIS_SURGE_PACKAGE:-}"

case "$BUILD_FROM_SOURCE:$OPTIONAL" in
  0:0|0:1|1:0|1:1) ;;
  *) die "ARTEMIS_SURGE_BUILD_FROM_SOURCE and ARTEMIS_SURGE_OPTIONAL must be 0 or 1" ;;
esac
if [ "$BUILD_FROM_SOURCE" = 1 ] && [ -n "$EXPLICIT" ]; then
  die "ARTEMIS_SURGE_PACKAGE and ARTEMIS_SURGE_BUILD_FROM_SOURCE=1 cannot be used together"
fi

source_available=0
if [ -f "$SOURCE/CMakeLists.txt" ] &&
   git -C "$SOURCE" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  source_available=1
fi

if [ "$BUILD_FROM_SOURCE" = 1 ]; then
  [ "$source_available" = 1 ] ||
    die "Surge XT source is not initialised: $SOURCE"
  source_version="$(sed -n 's/^project(Surge VERSION \([^ ]*\).*/\1/p' "$SOURCE/CMakeLists.txt" | head -n1)"
  [ "$source_version" = "$VERSION" ] ||
    die "Surge XT source version is $source_version, expected $VERSION"
  source_commit="$(git -C "$SOURCE" rev-parse HEAD)"
  [ -z "$(git -C "$SOURCE" status --porcelain --ignore-submodules=none)" ] ||
    die "Surge XT source or nested submodules are dirty"
  if [ -n "$EXPECTED_COMMIT" ] &&
     [ "${EXPECTED_COMMIT,,}" != "${source_commit,,}" ]; then
    die "Surge XT source commit $source_commit does not match expected commit $EXPECTED_COMMIT"
  fi
  EXPECTED_COMMIT="$source_commit"
elif [ -z "$EXPECTED_COMMIT" ] && [ -n "$EXPLICIT" ]; then
  [ -f "$EXPLICIT" ] || die "Surge package not found: $EXPLICIT"
  EXPECTED_COMMIT="$(dpkg-deb -f "$EXPLICIT" X-Artemis-Source-Commit 2>/dev/null || true)"
elif [ -z "$EXPECTED_COMMIT" ] && [ "$source_available" = 1 ]; then
  EXPECTED_COMMIT="$(git -C "$SOURCE" rev-parse HEAD)"
fi

is_git_commit "$EXPECTED_COMMIT" ||
  die "ARTEMIS_SURGE_COMMIT must be a 40-character Git commit when Surge source is not materialized"
commit="${EXPECTED_COMMIT,,}"
package_name="artemis-surge-xt_${VERSION}+artemis${REVISION}.g${commit:0:12}.${PROFILE}_arm64.deb"
if [ -n "$EXPLICIT" ]; then
  package="$EXPLICIT"
else
  package="$CACHE_DIR/$package_name"
fi
if [ "$BUILD_FROM_SOURCE" = 1 ]; then
  mkdir -p "$CACHE_DIR"
  "$BUILDER" "$ROOT_DIR" "$package"
fi
[ -f "$package" ] || die "Surge package not found: $package"
[ -f "$package.sha256" ] || die "Surge package checksum missing: $package.sha256"
read -r expected _ < "$package.sha256"
actual="$(sha256sum "$package" | awk '{print $1}')"
[ "$expected" = "$actual" ] || die "Surge package checksum mismatch"
[ "$(dpkg-deb -f "$package" Package)" = artemis-surge-xt ] || die "unexpected Surge package name"
[ "$(dpkg-deb -f "$package" Architecture)" = arm64 ] || die "Surge package is not arm64"
expected_version="${VERSION}+artemis${REVISION}.g${commit:0:12}.${PROFILE}"
[ "$(dpkg-deb -f "$package" Version)" = "$expected_version" ] || die "Surge package version/source mismatch"
[ "$(dpkg-deb -f "$package" X-Artemis-Source-Version)" = "$VERSION" ] || die "Surge package source version mismatch"
[ "$(dpkg-deb -f "$package" X-Artemis-Source-Commit)" = "$commit" ] || die "Surge package commit mismatch"
[ "$(dpkg-deb -f "$package" X-Artemis-Build-Profile)" = "$PROFILE" ] || die "Surge package profile mismatch"
installed_kib="$(dpkg-deb -f "$package" Installed-Size)"
case "$installed_kib:$MAX_MIB" in *[!0-9:]*) die "invalid Surge installed-size metadata or limit" ;; esac
install -d -m 0755 "$ROOT_DIR/etc/artemis"
rm -f "$ROOT_DIR/etc/profile.d/artemis-groovebox-surge.sh" "$ROOT_DIR/etc/environment.d/90-artemis-groovebox.conf"
if [ "$installed_kib" -gt "$((MAX_MIB * 1024))" ]; then
  printf 'installed=0\nreason=package-too-large\ninstalled_size_kib=%s\nlimit_mib=%s\n' "$installed_kib" "$MAX_MIB" > "$ROOT_DIR/etc/artemis/surge.env"
  [ "$OPTIONAL" = 1 ] || die "Surge package is larger than ${MAX_MIB} MiB"
  warn "leaving Surge XT out: package installs to $installed_kib KiB (limit ${MAX_MIB} MiB)"
  exit 0
fi

staged=/tmp/artemis-surge-xt.deb
install -m 0644 "$package" "$ROOT_DIR$staged"
"$CHROOT" "$ROOT_DIR" apt-get install --no-install-recommends -y "$staged"
rm -f "$ROOT_DIR$staged"
install -d -m 0755 "$ROOT_DIR/etc/profile.d"
cat > "$ROOT_DIR/etc/profile.d/artemis-groovebox-surge.sh" <<'EOF'
# Host-built SurgeXT replaces Groovebox's omitted third_party source checkout.
export GROOVEBOX_SURGE_XT_BIN=/usr/bin/surge-xt
export GROOVEBOX_AUTO_BUILD_SURGE=0
export GROOVEBOX_JACK_BRIDGE_BIN=/usr/bin/groovebox-jack
EOF
chmod 0644 "$ROOT_DIR/etc/profile.d/artemis-groovebox-surge.sh"
install -d -m 0755 "$ROOT_DIR/etc/environment.d"
cat > "$ROOT_DIR/etc/environment.d/90-artemis-groovebox.conf" <<'EOF'
GROOVEBOX_SURGE_XT_BIN=/usr/bin/surge-xt
GROOVEBOX_AUTO_BUILD_SURGE=0
GROOVEBOX_JACK_BRIDGE_BIN=/usr/bin/groovebox-jack
EOF
chmod 0644 "$ROOT_DIR/etc/environment.d/90-artemis-groovebox.conf"
printf 'installed=1\ninstalled_size_kib=%s\nlimit_mib=%s\npackage_version=%s\nsource_commit=%s\npackage_sha256=%s\n' \
  "$installed_kib" "$MAX_MIB" "$expected_version" "$commit" "$actual" > "$ROOT_DIR/etc/artemis/surge.env"
log "installed host-built Surge XT package ($installed_kib KiB)"
