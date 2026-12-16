#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
AUDIT="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_audit_audio_irq"
AUDIT_UNIT="$REPO_ROOT/build/rootfs/etc/systemd/system/artemis-audio-irq-audit.service"
JACK_UNIT="$REPO_ROOT/build/rootfs/etc/artemis/artemis-jack.service.in"
CODEC_UNIT="$REPO_ROOT/build/rootfs/etc/systemd/system/artemis-audio-codec-init.service"
CONFIGURE_KIOSK="$REPO_ROOT/build/scripts/configure_kiosk.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-audio-irq-audit-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

PROC_ROOT="$WORK_DIR/proc"
REALTIME_FILE="$WORK_DIR/realtime"
PS_STUB="$WORK_DIR/ps"
mkdir -p "$PROC_ROOT"

cat > "$PS_STUB" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
tid=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-p" ]; then
    tid="$2"
    shift 2
  else
    shift
  fi
done
[ -n "$tid" ] || exit 2
printf 'FF %s\n' "${IRQ_TEST_PRIORITY:-50}"
EOF
chmod +x "$PS_STUB"

run_audit() {
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
    ARTEMIS_PREEMPT_RT_EXPECTED="${IRQ_TEST_EXPECT_RT:-1}" \
    ARTEMIS_AUDIO_IRQ_POLICY=audit-only \
    ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN="${IRQ_TEST_PATTERN-i2s|rp1[-_]?dma}" \
    ARTEMIS_AUDIO_IRQ_AUDIT_ATTEMPTS=1 \
    ARTEMIS_KERNEL_REALTIME_FILE="$REALTIME_FILE" \
    ARTEMIS_PROC_ROOT="$PROC_ROOT" \
    ARTEMIS_PS_BIN="$PS_STUB" \
    "$AUDIT"
}

# A non-RT kernel is an explicit, read-only no-op even when no IRQ fixture is
# present.
printf '0\n' > "$REALTIME_FILE"
NON_RT_OUTPUT="$(IRQ_TEST_EXPECT_RT=0 run_audit)"
grep -qF 'preempt_rt=0 threadirqs=0 mutation=none' <<< "$NON_RT_OUTPUT"

printf '1\n' > "$REALTIME_FILE"
printf 'root=fixture rw threadirqs\n' > "$PROC_ROOT/cmdline"
cat > "$PROC_ROOT/interrupts" <<'EOF'
           CPU0       CPU1
 42:          1          2  GICv3  rp1_dma
  7:          0          3  GICv3  fe203000.i2s
 55:          4          0  GICv3  xhci-hcd
EOF
mkdir -p "$PROC_ROOT/401/task/401" "$PROC_ROOT/402/task/402"
printf 'irq/42-rp1_dma\n' > "$PROC_ROOT/401/task/401/comm"
printf 'irq/7-fe20300\n' > "$PROC_ROOT/402/task/402/comm"

# Shared/multiple candidate topology is reported, not treated as an exclusive
# IRQ and never promoted.
IRQ_TEST_PRIORITY=47 AUDIT_OUTPUT="$(IRQ_TEST_PRIORITY=47 run_audit)"
grep -qF 'matches=2 threads=2 topology=candidate health=ok reason=audited' <<< "$AUDIT_OUTPUT"
grep -qF 'scheduler_errors=0 mutation=none' <<< "$AUDIT_OUTPUT"
grep -qF 'irq=7 tid=402 class=FF priority=47 name=irq/7-fe20300' <<< "$AUDIT_OUTPUT"
grep -qF 'irq=42 tid=401 class=FF priority=47 name=irq/42-rp1_dma' <<< "$AUDIT_OUTPUT"

if grep -Eq '(^|[^[:alnum:]_])(chrt|taskset|sched_setscheduler|sched_setaffinity)([^[:alnum:]_]|$)' "$AUDIT"; then
  printf 'audio IRQ audit contains a scheduler mutation path\n' >&2
  exit 1
fi
grep -qxF 'RestrictRealtime=yes' "$AUDIT_UNIT"
grep -qxF 'CapabilityBoundingSet=' "$AUDIT_UNIT"
grep -qxF 'LimitRTPRIO=0' "$AUDIT_UNIT"

# Missing threadirqs is profile drift on a running PREEMPT_RT kernel.
printf 'root=fixture rw\n' > "$PROC_ROOT/cmdline"
if run_audit >/dev/null 2>&1; then
  printf 'audio IRQ audit accepted PREEMPT_RT without threadirqs\n' >&2
  exit 1
fi
printf 'root=fixture rw threadirqs\n' > "$PROC_ROOT/cmdline"

# Unknown action names are visible warnings, not a reason to brick JACK. The
# report points operators at the raw target evidence needed to configure a
# confirmed matcher.
cat > "$PROC_ROOT/interrupts" <<'EOF'
           CPU0       CPU1
 55:          4          0  GICv3  xhci-hcd
EOF
NO_MATCH_OUTPUT="$(run_audit)"
grep -qF 'topology=unknown health=warning reason=no-match mutation=none' <<< "$NO_MATCH_OUTPUT"
grep -qF "evidence=$PROC_ROOT/interrupts,$PROC_ROOT/irq/*/actions" <<< "$NO_MATCH_OUTPUT"

UNSET_OUTPUT="$(IRQ_TEST_PATTERN='' run_audit)"
grep -qF 'topology=unknown health=warning reason=matcher-unset mutation=none' <<< "$UNSET_OUTPUT"
grep -qF "evidence=$PROC_ROOT/interrupts,$PROC_ROOT/irq/*/actions" <<< "$UNSET_OUTPUT"

grep -qxF 'Before=artemis-audio-irq-audit.service artemis-jack.service' "$CODEC_UNIT"
grep -qxF 'Requires=artemis-audio-codec-init.service artemis-audio-irq-audit.service' "$JACK_UNIT"
grep -qxF 'After=sound.target artemis-audio-codec-init.service artemis-audio-irq-audit.service' "$JACK_UNIT"
grep -qF 'ARTEMIS_PREEMPT_RT_EXPECTED=$RT_KERNEL' "$CONFIGURE_KIOSK"
grep -qF 'ARTEMIS_AUDIO_IRQ_POLICY=audit-only' "$CONFIGURE_KIOSK"
grep -qF 'ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN=$AUDIO_IRQ_AUDIT_PATTERN' "$CONFIGURE_KIOSK"
grep -qF -- '--audio-irq-pattern REGEX' "$REPO_ROOT/build/build_image.sh"

printf 'audio IRQ audit tests passed\n'
