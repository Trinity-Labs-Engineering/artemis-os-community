#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
WORK_DIR="$(mktemp -d /tmp/artemis-auto-verity-test.XXXXXX)"
trap 'rm -rf -- "$WORK_DIR"' EXIT
BUNDLE="$WORK_DIR/auto-smoke.raucb"
INFO="$WORK_DIR/info.txt"

bash -n \
  "$REPO_ROOT/scripts/runners/auto.sh" \
  "$REPO_ROOT/scripts/build.sh" \
  "$REPO_ROOT/build/scripts/build_verity_smoke_bundle.sh"

export ARTEMIS_RAUC_CERT="$WORK_DIR/cert.pem" ARTEMIS_RAUC_KEY="$WORK_DIR/key.pem"
export ARTEMIS_RAUC_KEYRING="$ARTEMIS_RAUC_CERT"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=artemis-smoke-test \
  -keyout "$ARTEMIS_RAUC_KEY" -out "$ARTEMIS_RAUC_CERT" 2>/dev/null

ARTEMIS_BUILD_MODE=verity-smoke \
ARTEMIS_SMOKE_BUNDLE_OUTPUT="$BUNDLE" \
  "$REPO_ROOT/main.sh" auto -b

test -s "$BUNDLE"
rauc --keyring="$ARTEMIS_RAUC_KEYRING" info "$BUNDLE" > "$INFO"
grep -q 'Bundle Format:.*verity' "$INFO"
grep -q "Compatible:.*'artemis-cm5'" "$INFO"
grep -q "Version:.*'artemis-auto-verity-smoke'" "$INFO"
grep -q '\[rootfs\]' "$INFO"

printf 'main.sh auto -b signed verity bundle smoke test passed\n'
