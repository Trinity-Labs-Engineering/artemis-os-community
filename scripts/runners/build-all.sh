#!/usr/bin/env bash
if [[ -e /etc/artemis/build-profile || -e /etc/rauc/system.conf ]]; then
  /usr/local/sbin/artemis-source-policy || exit 1
fi
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
./main.sh -h build
./main.sh -g build
exec ./main.sh -l build
