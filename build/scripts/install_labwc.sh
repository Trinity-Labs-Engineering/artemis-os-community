#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: install_labwc.sh ROOT_DIR

Builds or reuses the locked Artemis-patched labwc package and installs it into
the mounted image.  The package is cached for subsequent image builds.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root
require_cmd dpkg-deb
require_cmd sha256sum

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
LOCK_FILE="$REPO_ROOT/build/config/source-lock.env"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -f "$LOCK_FILE" ] || die "source lock not found: $LOCK_FILE"

# Repository-controlled assignments only.
# shellcheck disable=SC1090
. "$LOCK_FILE"

LABWC_VERSION="$ARTEMIS_LOCK_LABWC_VERSION"
LABWC_COMMIT="$ARTEMIS_LOCK_LABWC_COMMIT"
DEBIAN_REVISION="$ARTEMIS_LOCK_LABWC_DEBIAN_REVISION"
PACKAGE_REVISION="$ARTEMIS_LOCK_LABWC_PACKAGE_REVISION"
SOURCE_SHA256="$ARTEMIS_LOCK_LABWC_SOURCE_SHA256"
PATCH_SHA256="$ARTEMIS_LOCK_LABWC_PATCH_SHA256"
PACKAGE_VERSION="${LABWC_VERSION}-${DEBIAN_REVISION}+artemis${PACKAGE_REVISION}"
CACHE_ROOT="${ARTEMIS_LABWC_CACHE_DIR:-${ARTEMIS_BUILD_CACHE_DIR:-$REPO_ROOT/build/cache}/labwc}"
PACKAGE_NAME="labwc_${PACKAGE_VERSION}_arm64.deb"
PACKAGE_PATH="$CACHE_ROOT/$PACKAGE_NAME"
BUILDER="${ARTEMIS_LABWC_PACKAGE_BUILDER:-$SCRIPT_DIR/build_labwc_package.sh}"

package_field() {
  dpkg-deb -f "$1" "$2" 2>/dev/null || true
}

package_is_valid() {
  local package="$1"
  local checksum_file="${package}.sha256"
  local expected actual

  [ -s "$package" ] && [ -s "$checksum_file" ] || return 1
  expected="$(awk 'NF { print $1; exit }' "$checksum_file")"
  actual="$(sha256sum "$package" | awk '{print $1}')"
  [ "$expected" = "$actual" ] || return 1
  [ "$(package_field "$package" Package)" = labwc ] || return 1
  [ "$(package_field "$package" Version)" = "$PACKAGE_VERSION" ] || return 1
  [ "$(package_field "$package" Architecture)" = arm64 ] || return 1
  [ "$(package_field "$package" X-Artemis-Source-Commit)" = "$LABWC_COMMIT" ] || return 1
  [ "$(package_field "$package" X-Artemis-Source-SHA256)" = "$SOURCE_SHA256" ] || return 1
  [ "$(package_field "$package" X-Artemis-Patch-SHA256)" = "$PATCH_SHA256" ] || return 1
  [ "$(package_field "$package" X-Artemis-Cursor-Policy)" = always-disabled-capable ] || return 1
}

if package_is_valid "$PACKAGE_PATH"; then
  log "reusing locked Artemis labwc package $PACKAGE_PATH"
else
  if [ -e "$PACKAGE_PATH" ] || [ -e "${PACKAGE_PATH}.sha256" ]; then
    warn "discarding invalid cached Artemis labwc package metadata"
    rm -f "$PACKAGE_PATH" "${PACKAGE_PATH}.sha256"
  fi
  mkdir -p "$CACHE_ROOT"
  "$BUILDER" "$ROOT_DIR" "$PACKAGE_PATH"
  package_is_valid "$PACKAGE_PATH" ||
    die "labwc package builder did not produce the locked Artemis package"
fi

STAGED_PACKAGE="/tmp/$PACKAGE_NAME"
cleanup() {
  rm -f "$ROOT_DIR$STAGED_PACKAGE"
}
trap cleanup EXIT
install -m 0644 "$PACKAGE_PATH" "$ROOT_DIR$STAGED_PACKAGE"

"$CHROOT" "$ROOT_DIR" /bin/bash -eu -o pipefail -c '
package_path="$1"
expected_version="$2"
expected_commit="$3"
expected_source_sha="$4"
expected_patch_sha="$5"

field() {
  dpkg-deb -f "$package_path" "$1" 2>/dev/null || true
}

[ "$(field Package)" = labwc ]
[ "$(field Version)" = "$expected_version" ]
[ "$(field Architecture)" = arm64 ]
[ "$(field X-Artemis-Source-Commit)" = "$expected_commit" ]
[ "$(field X-Artemis-Source-SHA256)" = "$expected_source_sha" ]
[ "$(field X-Artemis-Patch-SHA256)" = "$expected_patch_sha" ]
[ "$(field X-Artemis-Cursor-Policy)" = always-disabled-capable ]

apt-get install --allow-downgrades --reinstall --no-install-recommends -y "$package_path"
[ "$(dpkg-query -W -f=\${Version} labwc)" = "$expected_version" ]
[ "$(/usr/bin/labwc --artemis-no-cursor-check)" = artemis-no-cursor-supported ]
' artemis-install-labwc \
  "$STAGED_PACKAGE" \
  "$PACKAGE_VERSION" \
  "$LABWC_COMMIT" \
  "$SOURCE_SHA256" \
  "$PATCH_SHA256"

install -d -m 0755 "$ROOT_DIR/etc/artemis"
cat > "$ROOT_DIR/etc/artemis/labwc.env" <<EOF
ARTEMIS_LABWC_VERSION=$LABWC_VERSION
ARTEMIS_LABWC_PACKAGE_VERSION=$PACKAGE_VERSION
ARTEMIS_LABWC_SOURCE_COMMIT=$LABWC_COMMIT
ARTEMIS_LABWC_SOURCE_SHA256=$SOURCE_SHA256
ARTEMIS_LABWC_PATCH_SHA256=$PATCH_SHA256
ARTEMIS_LABWC_CURSOR_POLICY=always-disabled
EOF
chmod 0644 "$ROOT_DIR/etc/artemis/labwc.env"

rm -f "$ROOT_DIR$STAGED_PACKAGE"
trap - EXIT
log "installed labwc $PACKAGE_VERSION with permanent Artemis cursor suppression"
