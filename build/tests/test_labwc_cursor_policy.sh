#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
INSTALLER="$REPO_ROOT/build/scripts/install_labwc.sh"
BUILDER="$REPO_ROOT/build/scripts/build_labwc_package.sh"
PATCH_FILE="$REPO_ROOT/build/patches/labwc/0001-artemis-disable-cursor-permanently.patch"
KIOSK_UNIT="$REPO_ROOT/build/rootfs/etc/artemis/artemis-kiosk.service.in"
AUTOSTART_SOURCE="$REPO_ROOT/build/scripts/configure_kiosk.sh"
IMAGE_BUILDER="$REPO_ROOT/build/build_image.sh"
LOCK_VERIFIER="$REPO_ROOT/build/scripts/verify_source_lock.sh"
SOURCE_LOCK="$REPO_ROOT/build/config/source-lock.env"

WORK_DIR="$(mktemp -d /tmp/artemis-labwc-cursor-policy-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

# shellcheck source=build/config/source-lock.env
. "$SOURCE_LOCK"

PACKAGE_VERSION="${ARTEMIS_LOCK_LABWC_VERSION}-${ARTEMIS_LOCK_LABWC_DEBIAN_REVISION}+artemis${ARTEMIS_LOCK_LABWC_PACKAGE_REVISION}"
PACKAGE_NAME="labwc_${PACKAGE_VERSION}_arm64.deb"
ROOT_DIR="$WORK_DIR/root"
CACHE_DIR="$WORK_DIR/cache"
PACKAGE_ROOT="$WORK_DIR/package-root"
FIXTURE_PACKAGE="$WORK_DIR/$PACKAGE_NAME"
STUB_DIR="$WORK_DIR/bin"
CHROOT_LOG="$WORK_DIR/chroot.log"
BUILDER_LOG="$WORK_DIR/builder.log"
mkdir -p "$ROOT_DIR/tmp" "$CACHE_DIR" "$PACKAGE_ROOT/DEBIAN" "$PACKAGE_ROOT/usr/bin" "$STUB_DIR"

fail() {
  printf 'labwc cursor policy test failed: %s\n' "$*" >&2
  exit 1
}

bash -n "$INSTALLER"
bash -n "$BUILDER"
test -x "$INSTALLER"
test -x "$BUILDER"
test "$(sha256sum "$PATCH_FILE" | awk '{print $1}')" = "$ARTEMIS_LOCK_LABWC_PATCH_SHA256"

grep -qF 'cursor_always_disabled' "$PATCH_FILE"
grep -qF 'seat->cursor_visible = !server->cursor_always_disabled;' "$PATCH_FILE"
grep -qF 'if (seat->server->cursor_always_disabled)' "$PATCH_FILE"
grep -qF 'if (!seat->cursor_visible)' "$PATCH_FILE"
grep -qF 'ARTEMIS_OPTION_NO_CURSOR_CHECK' "$PATCH_FILE"
grep -qF 'XB-X-Artemis-Cursor-Policy: always-disabled-capable' "$BUILDER"
grep -qF 'ARTEMIS_LOCK_LABWC_PATCH_SHA256' "$LOCK_VERIFIER"

install_line="$(grep -nF '"$SCRIPT_DIR/scripts/install_labwc.sh" "$ROOT_DIR"' "$IMAGE_BUILDER" | cut -d: -f1)"
kiosk_line="$(grep -nF '"$SCRIPT_DIR/scripts/configure_kiosk.sh" "$ROOT_DIR"' "$IMAGE_BUILDER" | cut -d: -f1)"
[ -n "$install_line" ] && [ -n "$kiosk_line" ] && [ "$install_line" -lt "$kiosk_line" ] ||
  fail "the patched labwc package is not installed before kiosk configuration"

probe_line="$(grep -nF 'ExecStartPre=/usr/bin/labwc --artemis-no-cursor-check' "$KIOSK_UNIT" | cut -d: -f1)"
start_line="$(grep -nF 'ExecStart=/usr/bin/dbus-run-session -- /usr/bin/labwc --artemis-no-cursor' "$KIOSK_UNIT" | cut -d: -f1)"
[ -n "$probe_line" ] && [ -n "$start_line" ] && [ "$probe_line" -lt "$start_line" ] ||
  fail "the boot capability probe does not precede the no-cursor compositor start"
if grep -qF 'HideCursor' "$AUTOSTART_SOURCE"; then
  fail "cursor suppression must not be implemented as a labwc autostart action"
fi

cat > "$PACKAGE_ROOT/DEBIAN/control" <<EOF
Package: labwc
Version: $PACKAGE_VERSION
Architecture: arm64
Maintainer: Artemis OS <artemis@trinitylabs.co.uk>
Description: labwc cursor policy fixture
X-Artemis-Source-Commit: $ARTEMIS_LOCK_LABWC_COMMIT
X-Artemis-Source-SHA256: $ARTEMIS_LOCK_LABWC_SOURCE_SHA256
X-Artemis-Patch-SHA256: $ARTEMIS_LOCK_LABWC_PATCH_SHA256
X-Artemis-Cursor-Policy: always-disabled-capable
EOF
cat > "$PACKAGE_ROOT/usr/bin/labwc" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = --artemis-no-cursor-check ] && {
  printf 'artemis-no-cursor-supported\n'
  exit 0
}
exit 2
EOF
chmod 0755 "$PACKAGE_ROOT/usr/bin/labwc"
dpkg-deb --root-owner-group --build "$PACKAGE_ROOT" "$FIXTURE_PACKAGE" >/dev/null

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = -u ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod 0755 "$STUB_DIR/id"

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
[ "$1" = /bin/bash ]
package="$(find "$root_dir/tmp" -maxdepth 1 -type f -name 'labwc_*_arm64.deb' -print -quit)"
[ -s "$package" ]
[ "$(dpkg-deb -f "$package" X-Artemis-Cursor-Policy)" = always-disabled-capable ]
printf 'validated\t%s\n' "$(basename "$package")" >> "${ARTEMIS_TEST_CHROOT_LOG:?}"
EOF
chmod 0755 "$CHROOT_STUB"

BUILDER_STUB="$WORK_DIR/build_labwc_package.sh"
cat > "$BUILDER_STUB" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
output="$2"
install -m 0644 "${ARTEMIS_TEST_FIXTURE_PACKAGE:?}" "$output"
sha="$(sha256sum "$output" | awk '{print $1}')"
printf '%s  %s\n' "$sha" "$(basename "$output")" > "${output}.sha256"
printf 'built\n' >> "${ARTEMIS_TEST_BUILDER_LOG:?}"
EOF
chmod 0755 "$BUILDER_STUB"

run_installer() {
  PATH="$STUB_DIR:$PATH" \
    ARTEMIS_REPO_ROOT="$REPO_ROOT" \
    ARTEMIS_LABWC_CACHE_DIR="$CACHE_DIR" \
    ARTEMIS_LABWC_PACKAGE_BUILDER="$BUILDER_STUB" \
    ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
    ARTEMIS_TEST_CHROOT_LOG="$CHROOT_LOG" \
    ARTEMIS_TEST_FIXTURE_PACKAGE="$FIXTURE_PACKAGE" \
    ARTEMIS_TEST_BUILDER_LOG="$BUILDER_LOG" \
    "$INSTALLER" "$ROOT_DIR"
}

# A missing package must use the locked builder, install only after package
# metadata validation, and leave a target-side policy marker.
run_installer
grep -qxF built "$BUILDER_LOG"
grep -qxF $'validated\t'"$PACKAGE_NAME" "$CHROOT_LOG"
grep -qxF "ARTEMIS_LABWC_PACKAGE_VERSION=$PACKAGE_VERSION" "$ROOT_DIR/etc/artemis/labwc.env"
grep -qxF "ARTEMIS_LABWC_CURSOR_POLICY=always-disabled" "$ROOT_DIR/etc/artemis/labwc.env"
test ! -e "$ROOT_DIR/tmp/$PACKAGE_NAME"

# A valid cache hit must not invoke the builder again.
: > "$BUILDER_LOG"
: > "$CHROOT_LOG"
run_installer
test ! -s "$BUILDER_LOG"
grep -qxF $'validated\t'"$PACKAGE_NAME" "$CHROOT_LOG"

# A checksum mismatch must be rejected and rebuilt before installation.
printf 'invalid checksum  %s\n' "$PACKAGE_NAME" > "$CACHE_DIR/$PACKAGE_NAME.sha256"
: > "$BUILDER_LOG"
: > "$CHROOT_LOG"
run_installer
grep -qxF built "$BUILDER_LOG"
grep -qxF $'validated\t'"$PACKAGE_NAME" "$CHROOT_LOG"

printf 'labwc cursor policy tests passed\n'
