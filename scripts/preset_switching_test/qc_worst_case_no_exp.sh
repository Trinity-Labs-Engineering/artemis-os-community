#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ARTEMIS_HOST="${ARTEMIS_HOST:-dev@192.168.1.166}"
SETLIST_NAME="${SETLIST_NAME:-Worst Cases (no Exp)}"
RESULTS_ROOT="${RESULTS_ROOT:-$SCRIPT_DIR/results}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="$RESULTS_ROOT/qc_worst_case_no_exp_$STAMP"
SWITCHING_RESULTS_DIR="$RUN_DIR/switching"
XRUN_LOG="$RUN_DIR/xruns.jsonl"
XRUN_STDOUT="$RUN_DIR/xrun-monitor.log"
COMBINED_JSON="$RUN_DIR/combined_results.json"
COMBINED_TEXT="$RUN_DIR/results.txt"
REMOTE_RUN_DIR="/tmp/artemis-qc-worst-case-no-exp-${STAMP}-$$"
REMOTE_XRUN_LOG="$REMOTE_RUN_DIR/xruns.jsonl"
REMOTE_XRUN_PID="$REMOTE_RUN_DIR/xrun.pid"
SSH_CONTROL_PATH="${ARTEMIS_SSH_CONTROL_PATH:-/tmp/artemis-qc-worst-case-no-exp-$$-%C}"
STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

SSH_OPTIONS=(
  -o ControlMaster=auto
  -o ControlPersist=7200
  -o "ControlPath=$SSH_CONTROL_PATH"
  -o ConnectTimeout=15
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=3
)

SSH_CONNECTED=0
XRUN_STARTED=0
XRUN_STOPPED=0
XRUN_SSH_PID=""

remote_command() {
  local command
  printf -v command '%q ' "$@"
  ssh "${SSH_OPTIONS[@]}" -o BatchMode=yes "$ARTEMIS_HOST" "$command"
}

stop_xrun() {
  if [[ "$XRUN_STARTED" != 1 || "$XRUN_STOPPED" == 1 ]]; then
    return 0
  fi
  XRUN_STOPPED=1
  remote_command python3 -c \
    'import os, signal, sys; from pathlib import Path; pid_path=Path(sys.argv[1]); log=sys.argv[2].encode(); pid=int(pid_path.read_text()); cmd=Path(f"/proc/{pid}/cmdline").read_bytes(); assert log in cmd, "refusing to signal an unexpected process"; os.kill(pid, signal.SIGTERM)' \
    "$REMOTE_XRUN_PID" "$REMOTE_XRUN_LOG" || true

  local attempt
  for attempt in {1..30}; do
    if ! remote_command sh -c 'kill -0 "$1" 2>/dev/null' _ \
      "$(remote_command cat "$REMOTE_XRUN_PID" 2>/dev/null || printf 0)" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  if [[ -n "$XRUN_SSH_PID" ]]; then
    wait "$XRUN_SSH_PID" 2>/dev/null || true
  fi
}

collect_xrun_log() {
  if [[ "$SSH_CONNECTED" == 1 ]]; then
    remote_command cat "$REMOTE_XRUN_LOG" >"$XRUN_LOG" 2>/dev/null || true
  fi
}

cleanup() {
  local status=$?
  trap - EXIT
  stop_xrun || true
  collect_xrun_log || true
  if [[ "$SSH_CONNECTED" == 1 ]]; then
    ssh "${SSH_OPTIONS[@]}" -O exit "$ARTEMIS_HOST" >/dev/null 2>&1 || true
  fi
  exit "$status"
}
trap cleanup EXIT

mkdir -p "$SWITCHING_RESULTS_DIR"
echo "Results: $RUN_DIR"
echo "Connecting to $ARTEMIS_HOST (OpenSSH may request the device password once)..."
ssh "${SSH_OPTIONS[@]}" -M -N -f "$ARTEMIS_HOST"
SSH_CONNECTED=1

remote_command mkdir -m 700 "$REMOTE_RUN_DIR"

if [[ -n "${XRUN_REMOTE_SCRIPT:-}" ]]; then
  REMOTE_XRUN_SCRIPT="$XRUN_REMOTE_SCRIPT"
else
  REMOTE_XRUN_SCRIPT="$(remote_command sh -c '
    for path in \
      "$HOME/artemis-os/src/houston/bin/xrun_test.py" \
      "$HOME/houston/bin/xrun_test.py" \
      /home/artemis/artemis-os/src/houston/bin/xrun_test.py \
      /opt/artemis/src/houston/bin/xrun_test.py; do
      if [ -f "$path" ]; then printf "%s\n" "$path"; exit 0; fi
    done
    exit 1
  ')" || {
    echo "Could not find Houston's bin/xrun_test.py on $ARTEMIS_HOST." >&2
    exit 1
  }
fi

echo "Starting device XRUN monitor: $REMOTE_XRUN_SCRIPT"
remote_command sh -c 'printf "%s\n" "$$" >"$1"; exec python3 -u "$2" --output "$3"' \
  _ "$REMOTE_XRUN_PID" "$REMOTE_XRUN_SCRIPT" "$REMOTE_XRUN_LOG" \
  >"$XRUN_STDOUT" 2>&1 &
XRUN_SSH_PID=$!
XRUN_STARTED=1

echo "Waiting for valid VL1 and VL2 baseline samples..."
XRUN_READY=0
for attempt in {1..30}; do
  if ! kill -0 "$XRUN_SSH_PID" 2>/dev/null; then
    echo "XRUN monitor exited before the switching test; see $XRUN_STDOUT" >&2
    exit 1
  fi
  if remote_command cat "$REMOTE_XRUN_LOG" 2>/dev/null | python3 -c '
import json, sys
ready = set()
for line in sys.stdin:
    try:
        row = json.loads(line)
    except json.JSONDecodeError:
        continue
    if row.get("type") == "sample" and row.get("diagnostics", {}).get("available"):
        ready.add(row.get("instance"))
raise SystemExit(0 if ready == {"VL1", "VL2"} else 1)
'; then
    XRUN_READY=1
    break
  fi
  sleep 1
done
if [[ "$XRUN_READY" != 1 ]]; then
  echo "Both device XRUN counters did not become available within 30 seconds." >&2
  exit 1
fi

echo "Running host switching test across setlist: $SETLIST_NAME"
set +e
ARTEMIS_HOST="$ARTEMIS_HOST" ARTEMIS_SSH_CONTROL_PATH="$SSH_CONTROL_PATH" \
  "$SCRIPT_DIR/test.sh" \
  --waveform bass --frequency 50 --amplitude 0.12 \
  --interval "${QC_INTERVAL_SECONDS:-1.5}" \
  --song-interval "${QC_SONG_INTERVAL_SECONDS:-1.5}" \
  --setlist-wait "${QC_SETLIST_WAIT_SECONDS:-3.0}" \
  "$@" \
  --setlist "$SETLIST_NAME" \
  --results-dir "$SWITCHING_RESULTS_DIR"
SWITCHING_EXIT=$?
set -e

stop_xrun
collect_xrun_log
FINISHED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

mapfile -t SWITCHING_JSON_FILES < <(
  find "$SWITCHING_RESULTS_DIR" -mindepth 2 -maxdepth 2 -type f -name results.json -print
)
if [[ "${#SWITCHING_JSON_FILES[@]}" != 1 ]]; then
  echo "Expected one switching results.json, found ${#SWITCHING_JSON_FILES[@]}." >&2
  SWITCHING_JSON=""
else
  SWITCHING_JSON="${SWITCHING_JSON_FILES[0]}"
fi

set +e
python3 - "$SWITCHING_JSON" "$XRUN_LOG" "$COMBINED_JSON" "$COMBINED_TEXT" \
  "$SWITCHING_EXIT" "$ARTEMIS_HOST" "$SETLIST_NAME" "$REMOTE_XRUN_SCRIPT" \
  "$STARTED_AT" "$FINISHED_AT" <<'PY'
import json
import os
from pathlib import Path
import sys

(switching_path_text, xrun_path_text, output_text, report_text,
 switching_exit_text, host, setlist, remote_script, started_at, finished_at) = sys.argv[1:]
switching_exit = int(switching_exit_text)
output_path = Path(output_text)
run_dir = output_path.parent

switching_path = Path(switching_path_text) if switching_path_text else None
switching = None
switching_manifest = None
switching_error = None
if switching_path is None or not switching_path.is_file():
    switching_error = "switching results.json is missing"
else:
    try:
        switching = json.loads(switching_path.read_text())
        manifest_path = switching_path.with_name("test_manifest.json")
        if manifest_path.is_file():
            switching_manifest = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        switching_error = f"could not read switching results: {exc}"

xrun_path = Path(xrun_path_text)
records = []
xrun_errors = []
if xrun_path.is_file():
    for number, line in enumerate(xrun_path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            xrun_errors.append(f"malformed XRUN JSONL line {number}: {exc}")
else:
    xrun_errors.append("XRUN JSONL artifact is missing")

header = records[0] if records else {}
summary = records[-1] if records else {}
if header.get("type") != "start":
    xrun_errors.append("XRUN log is missing its start record")
if summary.get("type") != "summary":
    xrun_errors.append("XRUN log is missing its final summary")
if summary.get("reason") != "SIGTERM":
    xrun_errors.append(f"XRUN monitor ended with {summary.get('reason')!r}, not SIGTERM")

instances = summary.get("instances", {}) if isinstance(summary, dict) else {}
if set(instances) != {"VL1", "VL2"}:
    xrun_errors.append("XRUN summary does not contain exactly VL1 and VL2")

instance_details = {}
for name in ("VL1", "VL2"):
    row = instances.get(name, {}) if isinstance(instances, dict) else {}
    samples = [item for item in records
               if item.get("type") == "sample" and item.get("instance") == name]
    callbacks = [item.get("diagnostics", {}).get("callbackCount") for item in samples]
    callbacks = [value for value in callbacks
                 if isinstance(value, (int, float)) and not isinstance(value, bool)]
    detail = {
        "observedXruns": row.get("observedXruns"),
        "successfulSamples": row.get("successfulSamples"),
        "unavailableSamples": row.get("unavailableSamples"),
        "counterResets": row.get("counterResets"),
        "firstCallbackCount": callbacks[0] if callbacks else None,
        "lastCallbackCount": callbacks[-1] if callbacks else None,
    }
    instance_details[name] = detail
    if row.get("successfulSamples", 0) < 2:
        xrun_errors.append(f"{name}: fewer than two successful samples")
    for key in ("observedXruns", "unavailableSamples", "counterResets"):
        if row.get(key) != 0:
            xrun_errors.append(f"{name}: {key}={row.get(key)!r}")
    if len(callbacks) < 2 or callbacks[-1] <= callbacks[0]:
        xrun_errors.append(f"{name}: audio callbacks did not advance")

switching_passed = bool(
    switching_exit == 0
    and switching_error is None
    and switching.get("execution_status") == "completed"
    and not switching.get("failure")
)
xrun_passed = not xrun_errors
passed = switching_passed and xrun_passed

def relative(path):
    return os.path.relpath(path, run_dir) if path else None

combined = {
    "schemaVersion": 1,
    "scenario": "qc-worst-case-no-exp",
    "setlist": setlist,
    "device": {"host": host, "xrunScript": remote_script},
    "startedAt": started_at,
    "finishedAt": finished_at,
    "passed": passed,
    "switching": {
        "passed": switching_passed,
        "runnerExitCode": switching_exit,
        "error": switching_error,
        "artifact": relative(switching_path),
        "manifestArtifact": relative(switching_path.with_name("test_manifest.json")) if switching_path else None,
        "manifest": switching_manifest,
        "results": switching,
    },
    "xruns": {
        "passed": xrun_passed,
        "errors": xrun_errors,
        "durationSeconds": summary.get("durationSeconds"),
        "instances": instance_details,
        "summary": summary if summary.get("type") == "summary" else None,
        "artifact": relative(xrun_path),
        "monitorOutputArtifact": "xrun-monitor.log",
    },
}
output_path.write_text(json.dumps(combined, indent=2, allow_nan=False) + "\n")

switch_detail = "PASS" if switching_passed else f"FAIL (exit {switching_exit})"
xrun_detail = "PASS" if xrun_passed else "FAIL (" + "; ".join(xrun_errors) + ")"
lines = [
    f"TEST RESULT: {'PASS' if passed else 'FAIL'}",
    f"Setlist: {setlist}",
    f"Device: {host}",
    f"Switching: {switch_detail}",
    f"XRUNs: {xrun_detail}",
]
for name, detail in instance_details.items():
    lines.append(
        f"  {name}: xruns={detail['observedXruns']}, resets={detail['counterResets']}, "
        f"unavailable={detail['unavailableSamples']}, samples={detail['successfulSamples']}, "
        f"callbacks={detail['firstCallbackCount']}->{detail['lastCallbackCount']}"
    )
lines += [f"Combined JSON: {output_path}", f"XRUN log: {xrun_path}"]
if switching_path:
    lines.append(f"Switching JSON: {switching_path}")
Path(report_text).write_text("\n".join(lines) + "\n")
print("\n".join(lines))
raise SystemExit(0 if passed else 1)
PY
COMBINED_EXIT=$?
set -e

if [[ "$SWITCHING_EXIT" == 130 ]]; then
  exit 130
fi
exit "$COMBINED_EXIT"
