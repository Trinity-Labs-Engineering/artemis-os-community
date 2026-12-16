#!/usr/bin/env bash
set -euo pipefail
[ "$#" -eq 1 ] && [ -d "$1" ] || { printf 'Usage: assert_no_github_credentials.sh ROOT_DIR\n' >&2; exit 1; }
if compgen -G "$1/etc/ssh/ssh_host_*" >/dev/null || compgen -G "$1/data/system/ssh/ssh_host_*" >/dev/null; then
  printf '%s\n' '[artemis-build] validation failed: SSH host key in image' >&2
  exit 1
fi
for directory in home root opt srv tmp var/tmp data; do
  [ ! -d "$1/$directory" ] || {
    while IFS= read -r -d '' file; do
      if grep -IqE '^-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY-----\r?$' "$file"; then
        printf '[artemis-build] validation failed: client private key in image: %s\n' "$file" >&2
        exit 1
      fi
    done < <(find "$1/$directory" -type f -print0)
  }
done
