#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
CONFIGURE_INITRAMFS="$REPO_ROOT/build/scripts/configure_initramfs.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-configure-initramfs-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
STUB_DIR="$WORK_DIR/bin"
mkdir -p "$ROOT_DIR/etc/initramfs-tools/conf.d" "$STUB_DIR"

cat > "$ROOT_DIR/etc/initramfs-tools/initramfs.conf" <<'EOF'
MODULES=dep
EOF
cat > "$ROOT_DIR/etc/initramfs-tools/conf.d/raspberrypi" <<'EOF'
MODULES=dep
EOF

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod +x "$STUB_DIR/id"

PATH="$STUB_DIR:$PATH" "$CONFIGURE_INITRAMFS" "$ROOT_DIR"

CONF_FILE="$ROOT_DIR/etc/initramfs-tools/conf.d/zzzz-artemis-rootfs"
grep -qxF 'MODULES=most' "$CONF_FILE"
[ "$(stat -c '%a' "$CONF_FILE")" = "644" ]

MODULES=""
# shellcheck disable=SC1090
. "$ROOT_DIR/etc/initramfs-tools/initramfs.conf"
for config in "$ROOT_DIR"/etc/initramfs-tools/conf.d/*; do
  # shellcheck disable=SC1090
  . "$config"
done
[ "$MODULES" = "most" ]

printf 'configure_initramfs offline-root policy test passed\n'
