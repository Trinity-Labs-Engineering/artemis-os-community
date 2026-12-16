#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
mkdir -p "$WORK_DIR/root/home/dev/.ssh" "$WORK_DIR/root/root" "$WORK_DIR/root/opt/app" "$WORK_DIR/root/data/system/ssh"
ssh-keygen -q -t ed25519 -N '' -f "$WORK_DIR/key"
if "$REPO_ROOT/build/scripts/configure_github_ssh.sh" "$WORK_DIR/root" "$WORK_DIR/key" > "$WORK_DIR/log" 2>&1; then
  exit 1
fi
grep -qF 'GitHub SSH credentials cannot be included in any build' "$WORK_DIR/log"
test ! -e "$WORK_DIR/root/home/dev/.ssh/github_key_1"
GUARD="$REPO_ROOT/build/scripts/assert_no_github_credentials.sh"
cp "$WORK_DIR/key" "$WORK_DIR/root/data/system/ssh/ssh_host_ed25519_key"
if "$GUARD" "$WORK_DIR/root"; then exit 1; fi
rm "$WORK_DIR/root/data/system/ssh/ssh_host_ed25519_key"
"$GUARD" "$WORK_DIR/root"
for target in home/dev/.ssh/id_ed25519 root/key opt/app/renamed-key data/leaked-key; do
  cp "$WORK_DIR/key" "$WORK_DIR/root/$target"
  if "$GUARD" "$WORK_DIR/root" > "$WORK_DIR/log" 2>&1; then
    printf 'guard accepted private key in %s\n' "$target" >&2
    exit 1
  fi
  grep -qF 'client private key in image' "$WORK_DIR/log"
  rm "$WORK_DIR/root/$target"
done
printf 'GitHub credential exclusion tests passed\n'
