#!/usr/bin/env bash
set -euo pipefail
printf '[artemis-build] error: GitHub SSH credentials cannot be included in any build\n' >&2
exit 1
