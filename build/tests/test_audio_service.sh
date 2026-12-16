#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
JACK_SERVER="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_jack_server"
GOVERNOR="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_set_performance_governor"
HEALTHCHECK="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_jack_healthcheck"
CODEC_INIT="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_configure_audio_codec"
GUITARIX_PREPARE="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_prepare_guitarix_state"
GUITARIX_SERVER="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_guitarix_server"
GUITARIX_HEALTHCHECK="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_guitarix_healthcheck"
JACK_UNIT="$REPO_ROOT/build/rootfs/etc/artemis/artemis-jack.service.in"
GUITARIX_UNIT="$REPO_ROOT/build/rootfs/etc/artemis/artemis-guitarix@.service.in"
KIOSK_UNIT="$REPO_ROOT/build/rootfs/etc/artemis/artemis-kiosk.service.in"
CONFIGURE_KIOSK="$REPO_ROOT/build/scripts/configure_kiosk.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-audio-service-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

STUB_DIR="$WORK_DIR/bin"
JACK_LOG="$WORK_DIR/jackd.log"
MANAGED_JACK_LOG="$WORK_DIR/managed-jackd.log"
mkdir -p "$STUB_DIR"
cat > "$STUB_DIR/jackd" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" > "$JACK_LOG"
EOF
chmod +x "$STUB_DIR/jackd"
cat > "$STUB_DIR/jack_lsp" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
cat > "$STUB_DIR/jack_samplerate" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "${JACK_TEST_RATE:-48000}"
EOF
cat > "$STUB_DIR/jack_bufsize" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "${JACK_TEST_FRAMES:-32}"
EOF
cat > "$STUB_DIR/pgrep" <<'EOF'
#!/usr/bin/env bash
exit 1
EOF
cat > "$STUB_DIR/ps" <<'EOF'
#!/usr/bin/env bash
if [ "${GUITARIX_TEST_SCHEDULER:-0}" = "1" ]; then
  printf '123 123 %s %s 19 0 guitarix\n' \
    "${GUITARIX_TEST_MAIN_CLASS:-TS}" "${GUITARIX_TEST_MAIN_PRIORITY:--}"
  if [ "${GUITARIX_TEST_NO_CALLBACK:-0}" != "1" ]; then
    printf '123 124 FF %s 90 1 gx-jack-main\n' "${GUITARIX_TEST_CALLBACK_PRIORITY:-75}"
    if [ "${GUITARIX_TEST_NO_INSERT_CALLBACK:-0}" != "1" ]; then
      printf '123 126 FF %s 90 1 gx-jack-insert\n' "${GUITARIX_TEST_INSERT_CALLBACK_PRIORITY:-75}"
    fi
  fi
  if [ -n "${GUITARIX_TEST_EXTRA_RT_THREAD:-}" ]; then
    printf '123 125 FF %s 89 2 %s\n' \
      "${GUITARIX_TEST_EXTRA_RT_PRIORITY:-79}" "$GUITARIX_TEST_EXTRA_RT_THREAD"
  fi
  if [ "${GUITARIX_TEST_TUNER_HELPER:-0}" = "1" ]; then
    printf '123 128 FF %s 89 2 guitarix\n' \
      "${GUITARIX_TEST_TUNER_PRIORITY:-69}"
  fi
  if [ "${GUITARIX_TEST_LEGACY_HELPERS:-0}" = "1" ]; then
    printf '123 127 FF %s 89 2 guitarix\n' \
      "${GUITARIX_TEST_PARALLEL_PRIORITY:-15}"
    printf '123 128 FF %s 89 2 guitarix\n' \
      "${GUITARIX_TEST_TUNER_PRIORITY:-69}"
  fi
else
  printf '123 123 FF %s 90 1 jackd\n' "${JACK_TEST_RT_PRIORITY:-80}"
fi
EOF
chmod +x "$STUB_DIR/jack_lsp" "$STUB_DIR/jack_samplerate" "$STUB_DIR/jack_bufsize" "$STUB_DIR/pgrep" "$STUB_DIR/ps"
cat > "$STUB_DIR/arecord" <<'EOF'
#!/usr/bin/env bash
sleep 2
EOF
cp "$STUB_DIR/arecord" "$STUB_DIR/aplay"
chmod +x "$STUB_DIR/arecord" "$STUB_DIR/aplay"

# Drain stdout so the server's asynchronous tee has finished before log checks.
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  HOUSTON_JACK_LOG="$MANAGED_JACK_LOG" \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER" | cat

grep -qxF -- '-R -P 80 -d alsa -d hw:CS4282P,0 -i 2 -o 2 -r 48000 -p 32 -n 2' "$JACK_LOG"
grep -qF '[artemis-jack] starting boot profile rate=48000 frames=32 periods=2 priority=80' "$MANAGED_JACK_LOG"

if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_DEVICE=hw:wrong,0 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER" 2>/dev/null; then
  printf 'artemis_jack_server accepted an inherited JACK_DEVICE override\n' >&2
  exit 1
fi

SPLIT_DEVICE_CMDLINE="$WORK_DIR/jackd-split-device.cmdline"
printf '%s\0' jackd -R -P 80 -d alsa \
  -P hw:PCM3060,0 -C hw:PCM3060,1 -i 2 -o 2 -r 48000 -p 32 -n 2 \
  > "$SPLIT_DEVICE_CMDLINE"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_CMDLINE_FILE="$SPLIT_DEVICE_CMDLINE" \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_PLAYBACK_DEVICE=hw:PCM3060,0 \
  JACK_CAPTURE_DEVICE=hw:PCM3060,1 \
  "$HEALTHCHECK" 123
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_CMDLINE_FILE="$SPLIT_DEVICE_CMDLINE" \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_PLAYBACK_DEVICE=hw:PCM3060,0 \
  JACK_CAPTURE_DEVICE=hw:PCM3060,9 \
  "$HEALTHCHECK" 123 2>/dev/null; then
  printf 'artemis_jack_healthcheck accepted a drifted split capture device\n' >&2
  exit 1
fi

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=64 \
  JACK_PERIODS=2 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER"
grep -qxF -- '-R -P 80 -d alsa -d hw:CS4282P,0 -i 2 -o 2 -r 48000 -p 64 -n 2' "$JACK_LOG"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=128 \
  JACK_PERIODS=2 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER"
grep -qxF -- '-R -P 80 -d alsa -d hw:CS4282P,0 -i 2 -o 2 -r 48000 -p 128 -n 2' "$JACK_LOG"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=128 \
  JACK_PERIODS=3 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER"
grep -qxF -- '-R -P 80 -d alsa -d hw:CS4282P,0 -i 2 -o 2 -r 48000 -p 128 -n 3' "$JACK_LOG"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=256 \
  JACK_PERIODS=2 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER"
grep -qxF -- '-R -P 80 -d alsa -d hw:CS4282P,0 -i 2 -o 2 -r 48000 -p 256 -n 2' "$JACK_LOG"

if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_SERVICE_MANAGED=1 \
  JACK_REALTIME=1 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=3 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$JACK_SERVER" >/dev/null 2>&1; then
  printf 'artemis_jack_server accepted unsupported profile 32/3\n' >&2
  exit 1
fi

HEALTH_CMDLINE="$WORK_DIR/jackd.cmdline"
printf '%s\0' jackd -R -P 80 -d alsa -d hw:CS4282P,0 -i 2 -o 2 -r 48000 -p 32 -n 2 > "$HEALTH_CMDLINE"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_CMDLINE_FILE="$HEALTH_CMDLINE" \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$HEALTHCHECK" 123
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_CMDLINE_FILE="$HEALTH_CMDLINE" \
  JACK_TEST_FRAMES=64 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$HEALTHCHECK" 123 2>/dev/null; then
  printf 'artemis_jack_healthcheck accepted a drifted buffer size\n' >&2
  exit 1
fi
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_CMDLINE_FILE="$HEALTH_CMDLINE" \
  JACK_TEST_RT_PRIORITY=79 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$HEALTHCHECK" 123 2>/dev/null; then
  printf 'artemis_jack_healthcheck accepted scheduler priority drift\n' >&2
  exit 1
fi

WRONG_DEVICE_CMDLINE="$WORK_DIR/jackd-wrong-device.cmdline"
printf '%s\0' jackd -R -P 80 -d alsa -d hw:WrongCard,0 -i 2 -o 2 -r 48000 -p 32 -n 2 > "$WRONG_DEVICE_CMDLINE"
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_JACK_CMDLINE_FILE="$WRONG_DEVICE_CMDLINE" \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  JACK_PLAYBACK_DEVICE=hw:CS4282P,0 \
  JACK_CAPTURE_DEVICE=hw:CS4282P,0 \
  "$HEALTHCHECK" 123 2>/dev/null; then
  printf 'artemis_jack_healthcheck accepted a drifted ALSA device\n' >&2
  exit 1
fi

CPUFREQ_ROOT="$WORK_DIR/cpufreq"
mkdir -p "$CPUFREQ_ROOT/policy0" "$CPUFREQ_ROOT/policy2"
printf '%s\n' powersave > "$CPUFREQ_ROOT/policy0/scaling_governor"
printf '%s\n' schedutil > "$CPUFREQ_ROOT/policy2/scaling_governor"
ARTEMIS_CPUFREQ_ROOT="$CPUFREQ_ROOT" "$GOVERNOR"
grep -qxF performance "$CPUFREQ_ROOT/policy0/scaling_governor"
grep -qxF performance "$CPUFREQ_ROOT/policy2/scaling_governor"
ARTEMIS_CPUFREQ_ROOT="$WORK_DIR/missing-cpufreq" "$GOVERNOR"
mkdir -p "$CPUFREQ_ROOT/policy3/scaling_governor"
if ARTEMIS_CPUFREQ_ROOT="$CPUFREQ_ROOT" "$GOVERNOR" >/dev/null 2>&1; then
  printf 'performance governor setup accepted an incomplete policy update\n' >&2
  exit 1
fi

ASOUND_ROOT="$WORK_DIR/asound"
mkdir -p "$ASOUND_ROOT"
printf ' 0 [PCM3060        ]: Artemis - PCM3060\n' > "$ASOUND_ROOT/cards"
printf '%s\n' \
  '00-00: PCM3060 playback 1' \
  '00-01: PCM3060 capture 1' > "$ASOUND_ROOT/pcm"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_AUDIO_CODEC=pcm3060 \
  ARTEMIS_ASOUND_ROOT="$ASOUND_ROOT" \
  ARTEMIS_PCM3060_READY_ATTEMPTS=1 \
  "$CODEC_INIT"

GUITARIX_RUNTIME_ROOT="$WORK_DIR/guitarix-runtime"
GUITARIX_VL1_CONFIG="$GUITARIX_RUNTIME_ROOT/artemis-guitarix-vl1/config"
GUITARIX_VL2_CONFIG="$GUITARIX_RUNTIME_ROOT/artemis-guitarix-vl2/config"
mkdir -p "$GUITARIX_VL1_CONFIG/guitarix/banks" "$GUITARIX_VL2_CONFIG/guitarix/banks"
touch \
  "$GUITARIX_VL1_CONFIG/guitarix/primary_rc" \
  "$GUITARIX_VL1_CONFIG/guitarix/keep.json" \
  "$GUITARIX_VL1_CONFIG/guitarix/banks/scratchpad.gx" \
  "$GUITARIX_VL2_CONFIG/guitarix/secondary_rc" \
  "$GUITARIX_VL2_CONFIG/guitarix/banks/scratchpad.gx"
ARTEMIS_GUITARIX_RUNTIME_ROOT="$GUITARIX_RUNTIME_ROOT" \
  XDG_CONFIG_HOME="$GUITARIX_VL1_CONFIG" \
  XDG_CACHE_HOME="$GUITARIX_RUNTIME_ROOT/artemis-guitarix-vl1/cache" \
  XDG_STATE_HOME="$GUITARIX_RUNTIME_ROOT/artemis-guitarix-vl1/state" \
  "$GUITARIX_PREPARE" vl1
test ! -e "$GUITARIX_VL1_CONFIG/guitarix/primary_rc"
test ! -e "$GUITARIX_VL1_CONFIG/guitarix/banks/scratchpad.gx"
test -e "$GUITARIX_VL1_CONFIG/guitarix/keep.json"
test -e "$GUITARIX_VL2_CONFIG/guitarix/secondary_rc"
test -e "$GUITARIX_VL2_CONFIG/guitarix/banks/scratchpad.gx"
if ARTEMIS_GUITARIX_RUNTIME_ROOT="$GUITARIX_RUNTIME_ROOT" \
  XDG_CONFIG_HOME="$GUITARIX_VL2_CONFIG" \
  XDG_CACHE_HOME="$GUITARIX_RUNTIME_ROOT/artemis-guitarix-vl1/cache" \
  XDG_STATE_HOME="$GUITARIX_RUNTIME_ROOT/artemis-guitarix-vl1/state" \
  "$GUITARIX_PREPARE" vl1 >/dev/null 2>&1; then
  printf 'Guitarix preparation accepted another instance config root\n' >&2
  exit 1
fi

GUITARIX_COMMAND="$WORK_DIR/guitarix-command.log"
ARTEMIS_GUITARIX_SERVICE_MANAGED=1 \
  JACK_NO_START_SERVER=1 \
  ARTEMIS_GUITARIX_EXECUTABLE=/bin/echo \
  HOUSTON_GUITARIX_PORT_A=7100 \
  HOUSTON_GUITARIX_JACK_NAME_A=test_vl1 \
  "$GUITARIX_SERVER" vl1 > "$GUITARIX_COMMAND"
grep -qxF -- '-N -K -p 7100 -n test_vl1' "$GUITARIX_COMMAND"
GUITARIX_JACK_CLIENT_MODE=single-client \
  ARTEMIS_GUITARIX_SERVICE_MANAGED=1 \
  JACK_NO_START_SERVER=1 \
  ARTEMIS_GUITARIX_EXECUTABLE=/bin/echo \
  HOUSTON_GUITARIX_PORT_A=7100 \
  HOUSTON_GUITARIX_JACK_NAME_A=test_vl1 \
  "$GUITARIX_SERVER" vl1 > "$GUITARIX_COMMAND"
grep -qxF -- '-N -K -D -p 7100 -n test_vl1' "$GUITARIX_COMMAND"
if ARTEMIS_GUITARIX_SERVICE_MANAGED=1 \
  JACK_NO_START_SERVER=1 \
  ARTEMIS_GUITARIX_EXECUTABLE=/bin/echo \
  "$GUITARIX_SERVER" invalid >/dev/null 2>&1; then
  printf 'artemis_guitarix_server accepted an unknown instance\n' >&2
  exit 1
fi

PROC_ROOT="$WORK_DIR/proc"
mkdir -p "$PROC_ROOT/123"
printf 'Cpus_allowed_list:\t0-3\n' > "$PROC_ROOT/123/status"
printf 'guitarix\n' > "$PROC_ROOT/123/comm"
GUITARIX_AUDIT="$WORK_DIR/guitarix-audit.log"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  JACK_SAMPLE_RATE=48000 \
  JACK_FRAMES_PER_PERIOD=32 \
  JACK_PERIODS=2 \
  JACK_REALTIME_PRIORITY=80 \
  "$GUITARIX_HEALTHCHECK" 123 > "$GUITARIX_AUDIT"
grep -qF 'affinity=0-3' "$GUITARIX_AUDIT"
grep -qF 'profile=48000/32/2 jack_priority=80 client_mode=multi-client' "$GUITARIX_AUDIT"
grep -qE '^123 123 TS ' "$GUITARIX_AUDIT"
grep -qE '^123 124 FF 75 .* gx-jack-main$' "$GUITARIX_AUDIT"
grep -qE '^123 126 FF 75 .* gx-jack-insert$' "$GUITARIX_AUDIT"
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_MAIN_CLASS=FF \
  GUITARIX_TEST_MAIN_PRIORITY=79 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted a realtime main thread\n' >&2
  exit 1
fi
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_CALLBACK_PRIORITY=80 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted a callback at JACK priority\n' >&2
  exit 1
fi
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  ARTEMIS_GUITARIX_HEALTH_TIMEOUT_SECONDS=1 \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_NO_CALLBACK=1 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted startup without a JACK callback thread\n' >&2
  exit 1
fi
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  ARTEMIS_GUITARIX_HEALTH_TIMEOUT_SECONDS=1 \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_NO_INSERT_CALLBACK=1 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix multi-client health check accepted a missing insert callback\n' >&2
  exit 1
fi
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_JACK_CLIENT_MODE=single-client \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_NO_INSERT_CALLBACK=1 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_EXTRA_RT_THREAD=model-worker \
  GUITARIX_TEST_EXTRA_RT_PRIORITY=79 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted an unrelated realtime model worker\n' >&2
  exit 1
fi
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_EXTRA_RT_THREAD=guitarixRT \
  GUITARIX_TEST_EXTRA_RT_PRIORITY=75 \
  GUITARIX_TEST_TUNER_HELPER=1 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_EXTRA_RT_THREAD=guitarixRT \
  GUITARIX_TEST_EXTRA_RT_PRIORITY=15 \
  GUITARIX_TEST_TUNER_HELPER=1 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted named parallel-worker priority drift\n' >&2
  exit 1
fi
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_EXTRA_RT_THREAD=guitarixRT \
  GUITARIX_TEST_EXTRA_RT_PRIORITY=75 \
  GUITARIX_TEST_TUNER_HELPER=1 \
  GUITARIX_TEST_TUNER_PRIORITY=68 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted named-topology tuner priority drift\n' >&2
  exit 1
fi
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_EXTRA_RT_THREAD=guitarix \
  GUITARIX_TEST_EXTRA_RT_PRIORITY=15 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted an incomplete unnamed helper topology\n' >&2
  exit 1
fi
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_LEGACY_HELPERS=1 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null
if PATH="$STUB_DIR:$PATH" \
  ARTEMIS_PROC_ROOT="$PROC_ROOT" \
  GUITARIX_TEST_SCHEDULER=1 \
  GUITARIX_TEST_LEGACY_HELPERS=1 \
  GUITARIX_TEST_TUNER_PRIORITY=68 \
  "$GUITARIX_HEALTHCHECK" 123 >/dev/null 2>&1; then
  printf 'Guitarix health check accepted unnamed helper priority drift\n' >&2
  exit 1
fi

grep -qxF 'ExecStart=/usr/local/bin/artemis_jack_server' "$JACK_UNIT"
grep -qxF 'ExecCondition=/bin/sh -c '\''test "$$ARTEMIS_JACK_SERVICE_MANAGED" = 1'\''' "$JACK_UNIT"
grep -qxF 'Wants=artemis-guitarix@vl1.service artemis-guitarix@vl2.service' "$JACK_UNIT"
grep -qxF 'ExecStartPost=/usr/local/bin/artemis_jack_healthcheck $MAINPID' "$JACK_UNIT"
grep -qxF 'ExecStartPre=+/usr/local/bin/artemis_set_performance_governor' "$JACK_UNIT"
grep -qxF 'LimitRTPRIO=80' "$JACK_UNIT"
grep -qxF 'LimitMEMLOCK=infinity' "$JACK_UNIT"
grep -qxF 'RuntimeDirectory=artemis' "$JACK_UNIT"
grep -qxF 'StandardOutput=journal' "$JACK_UNIT"
grep -qxF 'StandardError=journal' "$JACK_UNIT"
grep -qxF 'BindsTo=artemis-jack.service' "$GUITARIX_UNIT"
grep -qxF 'ExecCondition=/bin/sh -c '\''test "$$ARTEMIS_GUITARIX_SERVICE_MANAGED" = 1'\''' "$GUITARIX_UNIT"
grep -qxF 'Environment=ARTEMIS_GUITARIX_RUNTIME_ROOT=/run' "$GUITARIX_UNIT"
grep -qxF 'Environment=XDG_CONFIG_HOME=/run/artemis-guitarix-%i/config' "$GUITARIX_UNIT"
grep -qxF 'Environment=XDG_CACHE_HOME=/run/artemis-guitarix-%i/cache' "$GUITARIX_UNIT"
grep -qxF 'Environment=XDG_STATE_HOME=/run/artemis-guitarix-%i/state' "$GUITARIX_UNIT"
grep -qxF 'RuntimeDirectory=artemis-guitarix-%i' "$GUITARIX_UNIT"
grep -qxF 'RuntimeDirectoryMode=0700' "$GUITARIX_UNIT"
grep -qxF 'StandardOutput=journal' "$GUITARIX_UNIT"
grep -qxF 'StandardError=journal' "$GUITARIX_UNIT"
grep -qxF 'CPUSchedulingPolicy=other' "$GUITARIX_UNIT"
grep -qxF 'LimitRTPRIO=79' "$GUITARIX_UNIT"
grep -qxF 'LimitMEMLOCK=infinity' "$GUITARIX_UNIT"
grep -qxF 'ExecStartPre=/usr/local/bin/artemis_prepare_guitarix_state %i' "$GUITARIX_UNIT"
grep -qxF 'ExecStart=/usr/local/bin/artemis_guitarix_server %i' "$GUITARIX_UNIT"
grep -qxF 'ExecStartPost=/usr/local/bin/artemis_guitarix_healthcheck $MAINPID' "$GUITARIX_UNIT"
grep -qF 'exec "$launcher" -N -K -p "$port" -n "$jack_name"' "$GUITARIX_SERVER"
if grep -Eq '(^|[[:space:]])chrt([[:space:]]|$)|CPUSchedulingPolicy=(fifo|rr)' "$GUITARIX_UNIT"; then
  printf 'Guitarix service applies process-wide real-time scheduling\n' >&2
  exit 1
fi
if grep -qF 'artemis-guitarix-prepare.service' "$JACK_UNIT" "$GUITARIX_UNIT"; then
  printf 'audio units still reference the obsolete shared Guitarix preparation service\n' >&2
  exit 1
fi
grep -qxF 'After=systemd-user-sessions.service plymouth-start.service artemis-audio-buffer.service' "$KIOSK_UNIT"
# A bounded, file-only boot snapshot may precede the UI; recoverable audio
# processes must still never gate it or stop it when audio fails.
grep -qxF 'Wants=artemis-audio-buffer.service' "$KIOSK_UNIT"
if grep -qE '^(After|Requires|Wants)=.*(artemis-jack|artemis-guitarix@|artemis-audio-(codec|irq))|^Requires=.*artemis-audio-buffer' "$KIOSK_UNIT"; then
  printf 'artemis-kiosk boot is coupled to recoverable audio services\n' >&2
  exit 1
fi
grep -qxF 'EnvironmentFile=-/etc/artemis/audio.env' "$KIOSK_UNIT"
grep -qxF 'CPUSchedulingPolicy=other' "$KIOSK_UNIT"
if grep -qF 'RestrictRealtime=yes' "$KIOSK_UNIT"; then
  printf 'kiosk realtime restriction would prevent tuner/tape libjack callbacks\n' >&2
  exit 1
fi
grep -qF 'LimitRTPRIO=79' "$CONFIGURE_KIOSK"
grep -qF 'JACK_NO_AUDIO_RESERVATION=1' "$CONFIGURE_KIOSK"
grep -qF 'GUITARIX_JACK_CLIENT_MODE=multi-client' "$CONFIGURE_KIOSK"
grep -qF 'ARTEMIS_NAM_REFERENCE_LEVEL_DBU=$NAM_REFERENCE_LEVEL_DBU' "$CONFIGURE_KIOSK"
grep -qF 'JACK_PROFILE="${ARTEMIS_JACK_PROFILE:-32/2}"' "$CONFIGURE_KIOSK"
grep -qF 'NAM_COMPUTE_PROFILE="${ARTEMIS_NAM_COMPUTE_PROFILE:-a2-full}"' "$CONFIGURE_KIOSK"
grep -qF 'HOUSTON_NAM_COMPUTE_PROFILE=$NAM_COMPUTE_PROFILE' "$CONFIGURE_KIOSK"
grep -qF '030-artemis-audio-power' "$CONFIGURE_KIOSK"
if grep -qF 'NOPASSWD: /usr/local/sbin/artemis-audio-power' "$CONFIGURE_KIOSK"; then
  printf 'configure_kiosk still grants demand-driven audio restart access\n' >&2
  exit 1
fi
test ! -e "$REPO_ROOT/build/rootfs/usr/local/sbin/artemis-audio-power"
if grep -qF 'jack_bufsize' "$JACK_SERVER"; then
  printf 'managed JACK server must never invoke live buffer resizing\n' >&2
  exit 1
fi
grep -qxF 'actual_frames="$(jack_bufsize 2>&1 | last_integer)"' "$HEALTHCHECK"

"$SCRIPT_DIR/test_configure_kiosk_resident_audio.sh"

printf 'audio service tests passed\n'
