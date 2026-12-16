#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
BUILDER="$REPO_ROOT/build/scripts/build_surge_package.sh"
INSTALLER="$REPO_ROOT/build/scripts/install_surge.sh"
SIZE_REPORT="$REPO_ROOT/build/scripts/report_groovebox_payload_size.sh"

for script in "$BUILDER" "$INSTALLER" "$SIZE_REPORT"; do
  bash -n "$script"
done
test -x "$BUILDER"
test -x "$INSTALLER"
test -x "$SIZE_REPORT"
grep -qF -- '--target surge-xt_Standalone' "$BUILDER"
grep -qF -- '-DSURGE_BUILD_FX=ON' "$BUILDER"
grep -qF -- "--exclude 'resources/test-data/'" "$BUILDER"
grep -qF '/usr/share/surge-xt' "$BUILDER"
grep -qF '"$source_dir/debian/control"' "$BUILDER"
grep -qF 'cd "$source_dir"' "$BUILDER"
grep -qF 'ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB' "$INSTALLER"
grep -qF 'ARTEMIS_SURGE_COMMIT' "$INSTALLER"
grep -qF 'when Surge source is not materialized' "$INSTALLER"
grep -qF 'package-too-large' "$INSTALLER"
grep -qF 'require_cmd dpkg-deb' "$REPO_ROOT/build/build_image.sh"
grep -qF 'fits without relying on reclaimed metadata' "$SIZE_REPORT"

WORK_DIR="$(mktemp -d /tmp/artemis-install-surge-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT
ROOT_DIR="$WORK_DIR/root"
STUB_DIR="$WORK_DIR/bin"
PACKAGE="$WORK_DIR/artemis-surge-xt.deb"
MISSING_SOURCE="$WORK_DIR/source-not-materialized"
COMMIT=08b58a7602c77fc814f5d4a28307b783d1406fcc
mkdir -p "$ROOT_DIR/etc" "$ROOT_DIR/tmp" "$STUB_DIR"

cat > "$PACKAGE" <<EOF
Package: artemis-surge-xt
Version: 1.3.4+artemis1.g${COMMIT:0:12}.artemis-cm5-cortex-a76
Architecture: arm64
Installed-Size: 1
X-Artemis-Source-Version: 1.3.4
X-Artemis-Source-Commit: $COMMIT
X-Artemis-Build-Profile: artemis-cm5-cortex-a76
EOF
printf '%s  %s\n' "$(sha256sum "$PACKAGE" | awk '{print $1}')" "$(basename "$PACKAGE")" > "$PACKAGE.sha256"

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
cat > "$STUB_DIR/dpkg-deb" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
test "$1" = -f
file="$2"
field="$3"
sed -n "s/^${field}: //p" "$file" | head -n1
EOF
cat > "$WORK_DIR/chroot_exec.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
test "$1" = apt-get
test -f "$root_dir/tmp/artemis-surge-xt.deb"
install -d "$root_dir/usr/bin" "$root_dir/usr/share/surge-xt"
touch "$root_dir/usr/bin/surge-xt" "$root_dir/usr/bin/groovebox-jack"
chmod 0755 "$root_dir/usr/bin/surge-xt" "$root_dir/usr/bin/groovebox-jack"
EOF
chmod +x "$STUB_DIR/id" "$STUB_DIR/dpkg-deb" "$WORK_DIR/chroot_exec.sh"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$WORK_DIR/chroot_exec.sh" \
  ARTEMIS_REPO_ROOT="$REPO_ROOT" \
  ARTEMIS_SURGE_SOURCE="$MISSING_SOURCE" \
  ARTEMIS_SURGE_PACKAGE="$PACKAGE" \
  ARTEMIS_SURGE_COMMIT="$COMMIT" \
  ARTEMIS_SURGE_OPTIONAL=0 \
  "$INSTALLER" "$ROOT_DIR"

test -x "$ROOT_DIR/usr/bin/surge-xt"
test -x "$ROOT_DIR/usr/bin/groovebox-jack"
grep -qxF 'installed=1' "$ROOT_DIR/etc/artemis/surge.env"
grep -qxF "source_commit=$COMMIT" "$ROOT_DIR/etc/artemis/surge.env"
test ! -e "$ROOT_DIR/tmp/artemis-surge-xt.deb"

printf 'Surge package and size-guard contract tests passed\n'
