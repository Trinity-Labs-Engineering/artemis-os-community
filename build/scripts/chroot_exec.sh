#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: chroot_exec.sh ROOT_DIR COMMAND [ARG...]

Runs COMMAND inside the mounted Raspberry Pi OS root filesystem.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -ge 2 ] || { usage >&2; exit 2; }

require_root
require_cmd chroot

ROOT_DIR="$1"
shift

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

chroot "$ROOT_DIR" /usr/bin/env -i \
  HOME=/root \
  TERM="${TERM:-dumb}" \
  DEBIAN_FRONTEND=noninteractive \
  PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  "$@"
