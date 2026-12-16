#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
LAUNCHER="$REPO_ROOT/build/rootfs/usr/local/bin/start_artemis_launchpad_wayland"

WORK_DIR="$(mktemp -d /tmp/artemis-kiosk-recovery-test.XXXXXX)"
launcher_pid=""
cleanup() {
  if [ -n "$launcher_pid" ]; then
    kill "$launcher_pid" 2>/dev/null || true
    wait "$launcher_pid" 2>/dev/null || true
  fi
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

mkdir -p \
  "$WORK_DIR/home/launchpad/ui/dist" \
  "$WORK_DIR/home/houston/ui/dist" \
  "$WORK_DIR/runtime"
printf 'launchpad test assets\n' > "$WORK_DIR/home/launchpad/ui/dist/index.html"
printf 'houston test assets\n' > "$WORK_DIR/home/houston/ui/dist/index.html"
cat > "$WORK_DIR/home/launchpad/start_recovery_terminal.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

count=0
if [ -f "$ARTEMIS_TEST_RECOVERY_COUNT_FILE" ]; then
  count="$(cat "$ARTEMIS_TEST_RECOVERY_COUNT_FILE")"
fi
printf '%s\n' "$((count + 1))" > "$ARTEMIS_TEST_RECOVERY_COUNT_FILE"
if [[ -n ${ARTEMIS_TEST_RECOVERY_STARTED_AFTER:-} && ! -e $ARTEMIS_TEST_RECOVERY_STARTED_AFTER ]]; then
  cat "$ARTEMIS_TEST_COUNT_FILE" > "$ARTEMIS_TEST_RECOVERY_STARTED_AFTER"
fi
exit 0
EOF
chmod +x "$WORK_DIR/home/launchpad/start_recovery_terminal.sh"
cat > "$WORK_DIR/home/launchpad/start_launchpad.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

count=0
if [ -f "$ARTEMIS_TEST_COUNT_FILE" ]; then
  count="$(cat "$ARTEMIS_TEST_COUNT_FILE")"
fi
count=$((count + 1))
printf '%s\n' "$count" > "$ARTEMIS_TEST_COUNT_FILE"
printf '%s\n' "$LAUNCHPAD_APP_LOG_DIR" > "$ARTEMIS_TEST_STATE_FILE"
exit "${ARTEMIS_TEST_LAUNCHPAD_STATUS:-23}"
EOF
chmod +x "$WORK_DIR/home/launchpad/start_launchpad.sh"

ARTEMIS_HOME="$WORK_DIR/home" \
HOUSTON_DIR="$WORK_DIR/home/houston" \
LAUNCHPAD_DIR="$WORK_DIR/home/launchpad" \
LAUNCHPAD_APP_LOG_DIR=/proc/artemis-launchpad-test \
XDG_RUNTIME_DIR="$WORK_DIR/runtime" \
ARTEMIS_LAUNCHPAD_RESTART_DELAY_SECONDS=0.05 \
ARTEMIS_TEST_COUNT_FILE="$WORK_DIR/count" \
ARTEMIS_TEST_STATE_FILE="$WORK_DIR/state" \
ARTEMIS_TEST_RECOVERY_COUNT_FILE="$WORK_DIR/recovery-count" \
  "$LAUNCHER" &
launcher_pid=$!

attempt=0
while [ "$attempt" -lt 60 ]; do
  if [ -f "$WORK_DIR/count" ] && [ "$(cat "$WORK_DIR/count")" -ge 3 ]; then
    break
  fi
  sleep 0.05
  attempt=$((attempt + 1))
done

[ -f "$WORK_DIR/count" ]
[ "$(cat "$WORK_DIR/count")" -ge 3 ]
[ -f "$WORK_DIR/recovery-count" ]
[ "$(cat "$WORK_DIR/recovery-count")" -ge 2 ]
grep -qxF "$WORK_DIR/runtime/artemis-launchpad-recovery/houston/data/logs/launchpad" \
  "$WORK_DIR/state"

kill "$launcher_pid" 2>/dev/null || true
wait "$launcher_pid" 2>/dev/null || true
launcher_pid=""

# One clean exit retries React. A third short clean exit reaches native recovery.
ARTEMIS_HOME="$WORK_DIR/home" \
HOUSTON_DIR="$WORK_DIR/home/houston" \
LAUNCHPAD_DIR="$WORK_DIR/home/launchpad" \
LAUNCHPAD_APP_LOG_DIR="$WORK_DIR/clean-state/logs" \
XDG_RUNTIME_DIR="$WORK_DIR/runtime" \
ARTEMIS_LAUNCHPAD_RESTART_DELAY_SECONDS=0.05 \
ARTEMIS_TEST_LAUNCHPAD_STATUS=0 \
ARTEMIS_TEST_COUNT_FILE="$WORK_DIR/clean-count" \
ARTEMIS_TEST_STATE_FILE="$WORK_DIR/clean-state-file" \
ARTEMIS_TEST_RECOVERY_COUNT_FILE="$WORK_DIR/clean-recovery-count" \
ARTEMIS_TEST_RECOVERY_STARTED_AFTER="$WORK_DIR/clean-recovery-started-after" \
  "$LAUNCHER" &
launcher_pid=$!

attempt=0
while [ "$attempt" -lt 60 ]; do
  if [ -s "$WORK_DIR/clean-recovery-started-after" ]; then
    break
  fi
  sleep 0.05
  attempt=$((attempt + 1))
done

[ "$(cat "$WORK_DIR/clean-recovery-started-after")" -eq 3 ]

kill "$launcher_pid" 2>/dev/null || true
wait "$launcher_pid" 2>/dev/null || true
launcher_pid=""

# Two earlier boots that never painted must open recovery on this boot before
# invoking the React kiosk. Emulate only the persisted record.
slot=$(sed -nE 's/.*(^|[[:space:]])rauc[.]slot=([a-zA-Z0-9._-]+)($|[[:space:]]).*/\2/p' /proc/cmdline)
mkdir "$WORK_DIR/boot-state"
printf 'previous-boot 2\n' > "$WORK_DIR/boot-state/${slot:-default}.attempt"
ARTEMIS_HOME="$WORK_DIR/home" \
LAUNCHPAD_APP_LOG_DIR="$WORK_DIR/boot-state/logs" \
ARTEMIS_KIOSK_BOOT_STATE_DIR="$WORK_DIR/boot-state" \
XDG_RUNTIME_DIR="$WORK_DIR/runtime" \
ARTEMIS_LAUNCHPAD_RESTART_DELAY_SECONDS=1 \
ARTEMIS_TEST_LAUNCHPAD_STATUS=0 \
ARTEMIS_TEST_COUNT_FILE="$WORK_DIR/next-boot-count" \
ARTEMIS_TEST_STATE_FILE="$WORK_DIR/state" \
ARTEMIS_TEST_RECOVERY_COUNT_FILE="$WORK_DIR/next-boot-recovery-count" \
  "$LAUNCHER" &
launcher_pid=$!
for ((attempt=0; attempt<60; attempt++)); do
  [ ! -s "$WORK_DIR/next-boot-recovery-count" ] || break
  sleep 0.05
done
[ -s "$WORK_DIR/next-boot-recovery-count" ]
[ ! -e "$WORK_DIR/next-boot-count" ]
kill "$launcher_pid" 2>/dev/null || true
wait "$launcher_pid" 2>/dev/null || true
launcher_pid=""

mv "$WORK_DIR/home/houston/ui/dist/index.html" \
  "$WORK_DIR/home/houston/ui/dist/index.html.missing"

# Missing Houston assets are caught before Launchpad can paint and enter the
# same native recovery surface without invoking the React application.
ARTEMIS_HOME="$WORK_DIR/home" \
HOUSTON_DIR="$WORK_DIR/home/houston" \
LAUNCHPAD_DIR="$WORK_DIR/home/launchpad" \
LAUNCHPAD_APP_LOG_DIR="$WORK_DIR/missing-state/logs" \
XDG_RUNTIME_DIR="$WORK_DIR/runtime" \
ARTEMIS_LAUNCHPAD_RESTART_DELAY_SECONDS=0.05 \
ARTEMIS_TEST_LAUNCHPAD_STATUS=0 \
ARTEMIS_TEST_COUNT_FILE="$WORK_DIR/missing-count" \
ARTEMIS_TEST_STATE_FILE="$WORK_DIR/missing-state-file" \
ARTEMIS_TEST_RECOVERY_COUNT_FILE="$WORK_DIR/missing-recovery-count" \
  "$LAUNCHER" &
launcher_pid=$!

attempt=0
while [ "$attempt" -lt 60 ]; do
  if [ -f "$WORK_DIR/missing-recovery-count" ]; then
    break
  fi
  sleep 0.05
  attempt=$((attempt + 1))
done

[ -f "$WORK_DIR/missing-recovery-count" ]
[ ! -e "$WORK_DIR/missing-count" ]
grep -qF 'kiosk assets missing:' "$WORK_DIR/missing-state/logs/launchpad.log"

printf 'test_kiosk_recovery: PASS\n'
