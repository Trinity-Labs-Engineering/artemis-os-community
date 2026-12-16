#!/usr/bin/env bash
# Apply to a pre-optimisation Artemis image whose managed audio units cannot
# boot under systemd. Run on the target as root: sudo ./apply-audio-boot-hotfix.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  printf 'Run this hotfix as root, for example: sudo %s\n' "$0" >&2
  exit 2
fi

for command in install systemctl; do
  command -v "$command" >/dev/null 2>&1 || {
    printf 'Required command is unavailable: %s\n' "$command" >&2
    exit 2
  }
done

jack_dropin_dir=/etc/systemd/system/artemis-jack.service.d
guitarix_dropin_dir=/etc/systemd/system/artemis-guitarix@.service.d

install -d -m 0755 "$jack_dropin_dir" "$guitarix_dropin_dir"

cat > "$jack_dropin_dir/managed-audio.conf" <<'EOF'
[Service]
# The old unit sent service output to a /run file before that file could be
# opened. Use the journal and make the managed-audio gate explicit.
ExecCondition=
ExecCondition=/usr/bin/test 1 = 1
Environment=JACK_NO_AUDIO_RESERVATION=1
StandardOutput=journal
StandardError=journal
EOF

cat > "$guitarix_dropin_dir/managed-audio.conf" <<'EOF'
[Service]
# The ARM64 Guitarix package has named internal FIFO audio workers in addition
# to gx-jack-main/insert. The health check still rejects unknown workers and
# every worker at or above JACK's priority.
ExecCondition=
ExecCondition=/usr/bin/test 1 = 1
Environment="ARTEMIS_GUITARIX_RT_HELPER_THREAD_REGEX=^(guitarixRT|guitarix|gx-jack-(main|insert))$"
StandardOutput=journal
StandardError=journal
EOF

systemctl daemon-reload
systemctl reset-failed \
  artemis-jack.service \
  artemis-guitarix@vl1.service \
  artemis-guitarix@vl2.service
systemctl restart artemis-jack.service
systemctl restart artemis-guitarix@vl1.service artemis-guitarix@vl2.service

systemctl --no-pager --full status \
  artemis-jack.service \
  artemis-guitarix@vl1.service \
  artemis-guitarix@vl2.service
