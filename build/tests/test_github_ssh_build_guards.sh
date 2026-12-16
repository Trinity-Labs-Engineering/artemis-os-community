#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
BUILD_IMAGE="$REPO_ROOT/build/build_image.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-github-ssh-guards-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

STUB_DIR="$WORK_DIR/bin"
mkdir -p "$STUB_DIR" "$WORK_DIR/output"
touch "$WORK_DIR/base.img"
ssh-keygen -q -t ed25519 -N '' -C fixture -f "$WORK_DIR/github-key"
raw_key_data="$(<"$WORK_DIR/github-key")"

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod +x "$STUB_DIR/id"

run_builder_expect_failure() {
  local expected="$1"
  local log_file="$2"
  shift 2

  if PATH="$STUB_DIR:$PATH" "$BUILD_IMAGE" \
    --input "$WORK_DIR/base.img" \
    --output "$WORK_DIR/output/test.img" \
    "$@" > "$log_file" 2>&1; then
    printf 'builder unexpectedly accepted guarded GitHub SSH options\n' >&2
    exit 1
  fi
  grep -qF -- "$expected" "$log_file"
  [ ! -e "$WORK_DIR/output/test.img" ]
}

run_builder_expect_failure \
  'GitHub SSH credentials cannot be included in any build' \
  "$WORK_DIR/missing.log" \
  --enable-github-ssh

run_builder_expect_failure \
  'GitHub SSH credentials cannot be included in any build' \
  "$WORK_DIR/readonly.log" \
  --github-ssh-key-data "$raw_key_data" \
  --read-only-root

run_builder_expect_failure \
  'GitHub SSH credentials cannot be included in any build' \
  "$WORK_DIR/release.log" \
  --github-ssh-key "$WORK_DIR/github-key" \
  --release-channel production

run_builder_expect_failure \
  'GitHub SSH credentials cannot be included in any build' \
  "$WORK_DIR/invalid-raw.log" \
  --github-ssh-key-data 'not a private key'

run_builder_expect_failure \
  '--build-cache-dir must name a dedicated cache directory' \
  "$WORK_DIR/unsafe-cache.log" \
  --build-cache-dir /tmp/artemis-cache/../..

run_builder_expect_failure \
  '--build-cache-dir cannot be inside a host system directory' \
  "$WORK_DIR/system-cache.log" \
  --build-cache-dir /etc/artemis-cache

printf 'GitHub SSH build guard tests passed\n'
