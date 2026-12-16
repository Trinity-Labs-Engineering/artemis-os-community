#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# Every traversal measures all 20 preset pairs and one next-song transition.
# The boundary source rotates through S1..S5; ten traversals cover each twice.
# Long capture windows expose late completions without relaxing the 150 ms goal.
exec "$SCRIPT_DIR/test.sh" \
  --setlist WORST_CASE \
  --worst-case \
  --song-navigation pc-menu \
  --interval 1.5 \
  --song-interval 1.5 \
  --calibration-settle 1.0 \
  --setlist-wait 3.0 \
  --save-all-transitions \
  "$@"
