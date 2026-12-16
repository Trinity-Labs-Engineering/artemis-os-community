#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source "$repo_root/scripts/lib/build-profile.sh"
host="${ARTEMIS_BUILD_HOSTNAME:?Set ARTEMIS_BUILD_HOSTNAME to a host or SSH config alias}"
remote_dir="${ARTEMIS_BUILD_REPO_DIR:?Set ARTEMIS_BUILD_REPO_DIR to the remote checkout path}"
options=(-o ServerAliveInterval=30 -o ServerAliveCountMax=3)
if [[ -n "${ARTEMIS_BUILD_IDENTITY_FILE:-}" ]]; then
  options+=(-i "$ARTEMIS_BUILD_IDENTITY_FILE" -o IdentitiesOnly=yes)
fi
mkdir -p "$repo_root/build/output"
temporary="$(mktemp -- "$repo_root/build/output/.artemis-download.XXXXXXXX")"
trap 'rm -f -- "$temporary"' EXIT
scp "${options[@]}" -- "${ARTEMIS_BUILD_USER:+$ARTEMIS_BUILD_USER@}$host:$remote_dir/build/output/$ARTEMIS_BUNDLE_NAME" "$temporary"
mv -fT -- "$temporary" "$repo_root/build/output/$ARTEMIS_BUNDLE_NAME"
