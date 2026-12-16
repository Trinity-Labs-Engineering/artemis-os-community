#!/usr/bin/env bash
set -euo pipefail

# Parse the whole build before starting long-running commands. Rewriting this
# file during the chroot build must not shift Bash's next read into a command.
main() {
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: build_labwc_package.sh ROOT_DIR OUTPUT.deb

Builds the pinned, Artemis-patched labwc package inside an ARM64 image root.
This is a package build only; it does not start labwc or build an OS image.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 2 ] || { usage >&2; exit 2; }

require_root
require_cmd curl
require_cmd dpkg-deb
require_cmd sha256sum

ROOT_DIR="$1"
OUTPUT_DEB="$2"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
LOCK_FILE="$REPO_ROOT/build/config/source-lock.env"
PATCH_FILE="$REPO_ROOT/build/patches/labwc/0001-artemis-disable-cursor-permanently.patch"

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -f "$LOCK_FILE" ] || die "source lock not found: $LOCK_FILE"
[ -f "$PATCH_FILE" ] || die "labwc cursor suppression patch not found: $PATCH_FILE"

# Repository-controlled assignments only.
# shellcheck disable=SC1090
. "$LOCK_FILE"

LABWC_VERSION="$ARTEMIS_LOCK_LABWC_VERSION"
LABWC_COMMIT="$ARTEMIS_LOCK_LABWC_COMMIT"
DEBIAN_BASE_VERSION="$ARTEMIS_LOCK_LABWC_DEBIAN_BASE_VERSION"
DEBIAN_REVISION="$ARTEMIS_LOCK_LABWC_DEBIAN_REVISION"
PACKAGE_REVISION="$ARTEMIS_LOCK_LABWC_PACKAGE_REVISION"
SOURCE_SHA256="$ARTEMIS_LOCK_LABWC_SOURCE_SHA256"
DEBIAN_SHA256="$ARTEMIS_LOCK_LABWC_DEBIAN_SHA256"
PATCH_SHA256="$ARTEMIS_LOCK_LABWC_PATCH_SHA256"
PACKAGE_VERSION="${LABWC_VERSION}-${DEBIAN_REVISION}+artemis${PACKAGE_REVISION}"
BUILD_JOBS="${ARTEMIS_LABWC_BUILD_JOBS:-8}"
CLEAN_BUILD_DEPS="${ARTEMIS_LABWC_CLEAN_BUILD_DEPS:-1}"

for version_component in \
  "$LABWC_VERSION" "$DEBIAN_BASE_VERSION" "$DEBIAN_REVISION" "$PACKAGE_REVISION"
do
  case "$version_component" in
    ''|*[!0-9.+~-]*) die "invalid locked labwc package version component: $version_component" ;;
  esac
done
case "$LABWC_COMMIT" in
  ????????????????????????????????????????) ;;
  *) die "locked labwc commit must contain 40 characters" ;;
esac
case "$LABWC_COMMIT" in
  *[!0-9a-f]*) die "locked labwc commit is not a lowercase Git SHA" ;;
esac
for digest in "$SOURCE_SHA256" "$DEBIAN_SHA256" "$PATCH_SHA256"; do
  case "$digest" in
    ????????????????????????????????????????????????????????????????) ;;
    *) die "locked labwc SHA-256 must contain 64 characters" ;;
  esac
  case "$digest" in
    *[!0-9a-f]*) die "locked labwc SHA-256 is not lowercase hexadecimal" ;;
  esac
done
case "$CLEAN_BUILD_DEPS" in
  0|1) ;;
  *) die "ARTEMIS_LABWC_CLEAN_BUILD_DEPS must be 0 or 1" ;;
esac

ACTUAL_PATCH_SHA256="$(sha256sum "$PATCH_FILE" | awk '{print $1}')"
[ "$ACTUAL_PATCH_SHA256" = "$PATCH_SHA256" ] ||
  die "labwc patch SHA-256 is $ACTUAL_PATCH_SHA256, expected $PATCH_SHA256"

HOST_WORK="$(mktemp -d /tmp/artemis-labwc-package-input.XXXXXX)"
CHROOT_INPUT="/tmp/artemis-labwc-package-input"
CHROOT_SCRIPT="/tmp/artemis-build-labwc-package.sh"
CHROOT_OUTPUT="/tmp/artemis-labwc-package.deb"
cleanup() {
  rm -rf "$HOST_WORK"
  rm -rf "$ROOT_DIR$CHROOT_INPUT"
  rm -f "$ROOT_DIR$CHROOT_SCRIPT" "$ROOT_DIR$CHROOT_OUTPUT"
}
trap cleanup EXIT

SOURCE_ARCHIVE="$HOST_WORK/labwc-${LABWC_VERSION}.tar.gz"
DEBIAN_ARCHIVE="$HOST_WORK/labwc_${DEBIAN_BASE_VERSION}.debian.tar.xz"
SOURCE_URL="https://codeload.github.com/labwc/labwc/tar.gz/$LABWC_COMMIT"
DEBIAN_URL="https://deb.debian.org/debian/pool/main/l/labwc/labwc_${DEBIAN_BASE_VERSION}.debian.tar.xz"

log "downloading locked labwc $LABWC_VERSION source inputs"
curl -fL --retry 3 --output "$SOURCE_ARCHIVE" "$SOURCE_URL"
curl -fL --retry 3 --output "$DEBIAN_ARCHIVE" "$DEBIAN_URL"
[ "$(sha256sum "$SOURCE_ARCHIVE" | awk '{print $1}')" = "$SOURCE_SHA256" ] ||
  die "downloaded labwc source archive failed its locked checksum"
[ "$(sha256sum "$DEBIAN_ARCHIVE" | awk '{print $1}')" = "$DEBIAN_SHA256" ] ||
  die "downloaded labwc Debian archive failed its locked checksum"

install -d -m 0755 "$ROOT_DIR$CHROOT_INPUT"
install -m 0644 "$SOURCE_ARCHIVE" "$ROOT_DIR$CHROOT_INPUT/source.tar.gz"
install -m 0644 "$DEBIAN_ARCHIVE" "$ROOT_DIR$CHROOT_INPUT/debian.tar.xz"
install -m 0644 "$PATCH_FILE" "$ROOT_DIR$CHROOT_INPUT/artemis.patch"

cat > "$ROOT_DIR$CHROOT_SCRIPT" <<'CHROOT_BUILD'
#!/usr/bin/env bash
set -euo pipefail

labwc_version="$1"
source_commit="$2"
debian_revision="$3"
package_revision="$4"
source_sha256="$5"
patch_sha256="$6"
build_jobs="$7"
clean_build_deps="$8"
input_dir=/tmp/artemis-labwc-package-input
work_dir=/tmp/artemis-labwc-package-build
output=/tmp/artemis-labwc-package.deb
package_version="${labwc_version}-${debian_revision}+artemis${package_revision}"

fail() {
  printf '[artemis-build] error: %s\n' "$*" >&2
  exit 1
}

rm -rf "$work_dir"
rm -f "$output"
mkdir -p "$work_dir/source"
tar -xzf "$input_dir/source.tar.gz" -C "$work_dir/source" --strip-components=1
tar -xJf "$input_dir/debian.tar.xz" -C "$work_dir/source"
cd "$work_dir/source"
patch -p1 < "$input_dir/artemis.patch"

grep -qF "version: '$labwc_version'" meson.build ||
  fail "labwc source does not report locked version $labwc_version"

{
  printf 'labwc (%s) trixie; urgency=medium\n\n' "$package_version"
  printf '  * Add the Artemis permanent compositor cursor suppression mode.\n\n'
  printf ' -- Artemis OS <artemis@trinitylabs.co.uk>  Fri, 28 Aug 2026 00:00:00 +0000\n\n'
  cat debian/changelog
} > debian/changelog.artemis
mv debian/changelog.artemis debian/changelog

awk -v commit="$source_commit" -v source_sha="$source_sha256" \
    -v patch_sha="$patch_sha256" '
  { print }
  $0 == "Package: labwc" {
    # XB- fields are copied to the binary package with XB- removed by
    # dpkg-gencontrol. The resulting package fields retain the X-Artemis-
    # namespace used by image validation.
    print "XB-X-Artemis-Source-Commit: " commit
    print "XB-X-Artemis-Source-SHA256: " source_sha
    print "XB-X-Artemis-Patch-SHA256: " patch_sha
    print "XB-X-Artemis-Cursor-Policy: always-disabled-capable"
  }
' debian/control > debian/control.artemis
mv debian/control.artemis debian/control

build_dependencies=(
  build-essential
  cmake
  debhelper
  dpkg-dev
  gettext
  libcairo2-dev
  libdrm-dev
  libglib2.0-dev
  libinput-dev
  liblzma-dev
  libpango1.0-dev
  libpng-dev
  librsvg2-dev
  libsfdo-dev
  libwlroots-0.18-dev
  libxkbcommon-dev
  libxml2-dev
  meson
  ninja-build
  patch
  pkgconf
  scdoc
  wayland-protocols
)

packages_before="$work_dir/packages-before"
if [ "$clean_build_deps" = 1 ]; then
  dpkg-query -W -f='${binary:Package}\t${Status}\n' 2>/dev/null |
    awk '$NF == "installed" { print $1 }' | LC_ALL=C sort -u > "$packages_before"
fi

printf '[artemis-build] installing one-time labwc package build dependencies\n'
apt-get update
apt-get install --no-install-recommends -y "${build_dependencies[@]}"

for command_name in dpkg-buildpackage dpkg-deb meson ninja patch; do
  command -v "$command_name" >/dev/null 2>&1 ||
    fail "$command_name is required to build the labwc package"
done

if [ -z "$build_jobs" ]; then
  build_jobs=8
fi
case "$build_jobs" in
  ''|*[!0-9]*) fail "invalid labwc build job count: $build_jobs" ;;
esac
[ "$build_jobs" -gt 0 ] || fail "invalid labwc build job count: $build_jobs"

DEB_BUILD_OPTIONS="nocheck parallel=$build_jobs" \
  dpkg-buildpackage --build=binary --no-sign

built_package="$work_dir/labwc_${package_version}_arm64.deb"
[ -s "$built_package" ] || fail "labwc package build produced no $built_package"
[ "$(dpkg-deb -f "$built_package" Package)" = labwc ] ||
  fail "built labwc package has an unexpected package name"
[ "$(dpkg-deb -f "$built_package" Version)" = "$package_version" ] ||
  fail "built labwc package has an unexpected version"
[ "$(dpkg-deb -f "$built_package" Architecture)" = arm64 ] ||
  fail "built labwc package is not ARM64"
[ "$(dpkg-deb -f "$built_package" X-Artemis-Cursor-Policy)" = always-disabled-capable ] ||
  fail "built labwc package lacks the Artemis cursor policy marker"
install -m 0644 "$built_package" "$output"

if [ "$clean_build_deps" = 1 ]; then
  packages_after="$work_dir/packages-after"
  dpkg-query -W -f='${binary:Package}\t${Status}\n' 2>/dev/null |
    awk '$NF == "installed" { print $1 }' | LC_ALL=C sort -u > "$packages_after"
  mapfile -t introduced_packages < <(comm -13 "$packages_before" "$packages_after")
  if [ "${#introduced_packages[@]}" -gt 0 ]; then
    printf '[artemis-build] removing %s package(s) introduced solely for the labwc build\n' \
      "${#introduced_packages[@]}"
    apt-get purge -y "${introduced_packages[@]}"
  fi
fi

rm -rf "$work_dir"
CHROOT_BUILD
chmod 0755 "$ROOT_DIR$CHROOT_SCRIPT"

log "building Artemis labwc $PACKAGE_VERSION package in the ARM64 image root"
"$CHROOT" "$ROOT_DIR" "$CHROOT_SCRIPT" \
  "$LABWC_VERSION" \
  "$LABWC_COMMIT" \
  "$DEBIAN_REVISION" \
  "$PACKAGE_REVISION" \
  "$SOURCE_SHA256" \
  "$PATCH_SHA256" \
  "$BUILD_JOBS" \
  "$CLEAN_BUILD_DEPS"

[ -s "$ROOT_DIR$CHROOT_OUTPUT" ] ||
  die "labwc package build did not produce $CHROOT_OUTPUT"
mkdir -p "$(dirname "$OUTPUT_DEB")"
TEMP_OUTPUT="${OUTPUT_DEB}.tmp.$$"
TEMP_SHA="${OUTPUT_DEB}.sha256.tmp.$$"
install -m 0644 "$ROOT_DIR$CHROOT_OUTPUT" "$TEMP_OUTPUT"
PACKAGE_SHA256="$(sha256sum "$TEMP_OUTPUT" | awk '{print $1}')"
printf '%s  %s\n' "$PACKAGE_SHA256" "$(basename "$OUTPUT_DEB")" > "$TEMP_SHA"
chmod 0644 "$TEMP_SHA"
mv -f "$TEMP_OUTPUT" "$OUTPUT_DEB"
mv -f "$TEMP_SHA" "${OUTPUT_DEB}.sha256"

log "built reusable Artemis labwc package $OUTPUT_DEB"
}

# Exit from the same parsed command list, without reading the file again.
main "$@"; exit "$?"
