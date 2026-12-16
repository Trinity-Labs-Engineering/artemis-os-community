#!/usr/bin/env bash
set -euo pipefail

# Build-host preflight for the development credential installed by build.sh.
# It deliberately validates only public metadata, SSH authentication, and
# read access to this checkout's origin; private-key contents are never shown.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
KNOWN_HOSTS="$REPO_ROOT/build/config/github-known-hosts"

if [ -n "${ARTEMIS_GITHUB_SSH_KEY:-}" ]; then
  KEY_PATH="$ARTEMIS_GITHUB_SSH_KEY"
else
  KEY_PATH="${HOME:?HOME must be set}/.ssh/artemis_github"
fi

fail() {
  printf '[artemis-test] GitHub SSH credential preflight failed: %s\n' "$*" >&2
  exit 1
}

command -v git >/dev/null 2>&1 || fail 'git is required'
command -v realpath >/dev/null 2>&1 || fail 'realpath is required'
command -v ssh >/dev/null 2>&1 || fail 'ssh is required'
command -v ssh-keygen >/dev/null 2>&1 || fail 'ssh-keygen is required'

[ -f "$KEY_PATH" ] || fail "private key not found: $KEY_PATH (restore it or set ARTEMIS_GITHUB_SSH_KEY)"
KEY_PATH="$(realpath -e -- "$KEY_PATH")"
case "$KEY_PATH" in
  "$REPO_ROOT"/*) fail "private key must be outside the repository: $KEY_PATH" ;;
esac

grep -qE '^-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY-----$' "$KEY_PATH" ||
  fail "file does not contain SSH private-key material: $KEY_PATH"
KEY_DESCRIPTION="$(ssh-keygen -l -f "$KEY_PATH" 2>/dev/null)" ||
  fail "private key is invalid or unsupported: $KEY_PATH"
case "$KEY_DESCRIPTION" in
  *'(ED25519)'|*'(RSA)'|*'(ECDSA)') ;;
  *) fail "private key uses an unsupported key type: $KEY_PATH" ;;
esac

[ -f "$KNOWN_HOSTS" ] || fail "pinned GitHub known-hosts file is missing: $KNOWN_HOSTS"
ssh-keygen -l -f "$KNOWN_HOSTS" >/dev/null 2>&1 ||
  fail "pinned GitHub known-hosts file is invalid: $KNOWN_HOSTS"

# GitHub deliberately returns status 1 after a successful non-interactive
# authentication.  Require its success message as well as that status.
set +e
AUTH_OUTPUT="$(ssh -T -i "$KEY_PATH" \
  -o IdentitiesOnly=yes \
  -o BatchMode=yes \
  -o StrictHostKeyChecking=yes \
  -o "UserKnownHostsFile=\"$KNOWN_HOSTS\"" \
  git@github.com 2>&1)"
AUTH_STATUS=$?
set -e
if [ "$AUTH_STATUS" -ne 1 ] || ! grep -qF 'successfully authenticated' <<< "$AUTH_OUTPUT"; then
  fail 'key is not accepted by GitHub; add its public key to the correct GitHub account or restore the previously registered private key'
fi

ORIGIN_URL="$(git -C "$REPO_ROOT" remote get-url origin 2>/dev/null)" ||
  fail 'this checkout has no origin remote to validate'
case "$ORIGIN_URL" in
  git@github.com:*|ssh://git@github.com/*) ;;
  *) fail "origin is not a GitHub SSH remote: $ORIGIN_URL" ;;
esac

SSH_COMMAND="$(printf '%q ' ssh -i "$KEY_PATH" \
  -o IdentitiesOnly=yes \
  -o BatchMode=yes \
  -o StrictHostKeyChecking=yes \
  -o "UserKnownHostsFile=\"$KNOWN_HOSTS\"")"
GIT_SSH_COMMAND="$SSH_COMMAND" git -C "$REPO_ROOT" ls-remote --exit-code origin HEAD >/dev/null ||
  fail "key authenticated but cannot read this checkout's origin repository"

printf 'GitHub SSH credential preflight passed (%s)\n' "${KEY_DESCRIPTION%% *}"
