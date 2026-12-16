#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_initramfs.sh ROOT_DIR

Configures initramfs generation for an offline Artemis image root.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
CONF_DIR="$ROOT_DIR/etc/initramfs-tools/conf.d"
CONF_FILE="$CONF_DIR/zzzz-artemis-rootfs"

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

# MODULES=dep tries to infer the block device mounted at /. That cannot work
# reliably in an offline chroot because /proc/mounts names the builder's mount
# path and the corresponding loop node is deliberately absent from chroot /dev.
# A late-sorting snippet overrides Raspberry Pi OS defaults before apt can run
# update-initramfs from a kernel or initramfs-tools maintainer script.
install -d -m 0755 "$CONF_DIR"
cat > "$CONF_FILE" <<'EOF'
# Artemis images must generate initramfs files without probing the build host's
# root device. This also keeps A/B images portable across their rootfs slots.
MODULES=most
EOF
chmod 0644 "$CONF_FILE"

log "configured offline initramfs generation with MODULES=most"
