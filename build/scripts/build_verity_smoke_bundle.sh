#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"

usage() {
  cat <<'EOF'
Usage: build_verity_smoke_bundle.sh OUTPUT.raucb

Build and verify a small, signed RAUC verity bundle. This checks the host RAUC
toolchain and signing material without assembling a complete Artemis image.
EOF
}

die() {
  printf '[artemis-build] verity smoke error: %s\n' "$*" >&2
  exit 1
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

for command in dd grep mkdir mktemp mv rauc; do
  command -v "$command" >/dev/null 2>&1 || die "required command not found: $command"
done

case "$1" in
  /*) OUTPUT="$1" ;;
  *) OUTPUT="$PWD/$1" ;;
esac
case "$OUTPUT" in
  *.raucb) ;;
  *) die "output must use the .raucb extension" ;;
esac

KEYRING="${ARTEMIS_RAUC_KEYRING:-$REPO_ROOT/build/keyring/rauc-dev.cert.pem}"
CERT="${ARTEMIS_RAUC_CERT:-$KEYRING}"
KEY="${ARTEMIS_RAUC_KEY:-$HOME/.config/artemis/signing/rauc-dev.key.pem}"
[ -f "$KEYRING" ] || die "RAUC keyring not found: $KEYRING"
[ -f "$CERT" ] || die "RAUC signing certificate not found: $CERT"
[ -f "$KEY" ] || die "RAUC signing key not found: $KEY"

output_dir="$(dirname "$OUTPUT")"
mkdir -p "$output_dir"
WORK_DIR="$(mktemp -d "$output_dir/.artemis-verity-smoke.XXXXXX")"
cleanup() {
  rm -rf -- "$WORK_DIR"
}
trap cleanup EXIT

CONTENT_DIR="$WORK_DIR/content"
TMP_BUNDLE="$WORK_DIR/smoke.raucb"
INFO_FILE="$WORK_DIR/info.txt"
mkdir -p "$CONTENT_DIR"

# Incompressible input keeps the verity squashfs above RAUC's minimum size.
# It is a payload fixture, not a bootable filesystem image.
dd if=/dev/urandom of="$CONTENT_DIR/rootfs.ext4" bs=64K count=1 status=none
cat > "$CONTENT_DIR/manifest.raucm" <<'EOF'
[update]
compatible=artemis-cm5
version=artemis-auto-verity-smoke

[bundle]
format=verity

[image.rootfs]
filename=rootfs.ext4
EOF

printf '[artemis-build] building small signed verity smoke bundle\n'
rauc bundle \
  "--signing-keyring=$KEYRING" \
  "--cert=$CERT" \
  "--key=$KEY" \
  "$CONTENT_DIR" "$TMP_BUNDLE"

rauc "--keyring=$KEYRING" info "$TMP_BUNDLE" > "$INFO_FILE"
grep -q 'Bundle Format:.*verity' "$INFO_FILE" || die "RAUC did not produce a verity bundle"
grep -q "Compatible:.*'artemis-cm5'" "$INFO_FILE" || die "bundle compatibility is incorrect"
grep -q "Version:.*'artemis-auto-verity-smoke'" "$INFO_FILE" || die "bundle version is incorrect"

mv -f -- "$TMP_BUNDLE" "$OUTPUT"
chmod 0644 "$OUTPUT"
printf '[artemis-build] built and verified verity smoke bundle: %s\n' "$OUTPUT"
