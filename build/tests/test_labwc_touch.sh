#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_configure_labwc_touch"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

STUB_DIR="$WORK_DIR/bin"
mkdir -p "$STUB_DIR"
cat > "$STUB_DIR/wlr-randr" <<'EOF'
#!/usr/bin/env bash
printf 'DSI-1 connected\n'
EOF
cat > "$STUB_DIR/labwc" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$STUB_DIR/wlr-randr" "$STUB_DIR/labwc"

RC_FILE="$WORK_DIR/rc.xml"
PATH="$STUB_DIR:$PATH" ARTEMIS_LABWC_CONFIG_FILE="$RC_FILE" "$SCRIPT"
grep -qF '<touch mapToOutput="DSI-1" mouseEmulation="no" />' "$RC_FILE"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_LABWC_CONFIG_FILE="$RC_FILE" \
  ARTEMIS_LABWC_TOUCH_MOUSE_EMULATION=yes \
  "$SCRIPT"
grep -qF '<touch mapToOutput="DSI-1" mouseEmulation="yes" />' "$RC_FILE"

printf 'test_labwc_touch: PASS\n'
