#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
CONFIGURE_AUDIO="$REPO_ROOT/build/rootfs/usr/local/bin/artemis_configure_audio_codec"

WORK_DIR="$(mktemp -d /tmp/artemis-configure-audio-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

STUB_DIR="$WORK_DIR/bin"
AMIXER_LOG="$WORK_DIR/amixer.log"
mkdir -p "$STUB_DIR"

cat > "$STUB_DIR/amixer" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "$AMIXER_LOG"
EOF
chmod +x "$STUB_DIR/amixer"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_AUDIO_CODEC=none \
  "$CONFIGURE_AUDIO"
test ! -e "$AMIXER_LOG"

env -u ARTEMIS_AUDIO_CODEC \
  PATH="$STUB_DIR:$PATH" \
  "$CONFIGURE_AUDIO"

grep -qxF -- "-q -c CS4282P cset name=ADC12 Enable Switch on" "$AMIXER_LOG"
grep -qxF -- "-q -c CS4282P cset name=IN HPF Switch on" "$AMIXER_LOG"
grep -qxF -- "-q -c CS4282P cset name=DAC12 Enable Switch on" "$AMIXER_LOG"
grep -qxF -- "-q -c CS4282P cset name=OUT1 Volume 100%" "$AMIXER_LOG"
grep -qxF -- "-q -c CS4282P cset name=OUT2 Volume 100%" "$AMIXER_LOG"
grep -qxF -- "-q -c CS4282P cset name=IN1 Volume 100%" "$AMIXER_LOG"
grep -qxF -- "-q -c CS4282P cset name=IN2 Volume 100%" "$AMIXER_LOG"

: > "$AMIXER_LOG"
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_AUDIO_CODEC=cs4282p \
  ARTEMIS_CS4282P_CARD=CodecCard \
  ARTEMIS_CS4282P_PLAYBACK_VOLUME=0 \
  ARTEMIS_CS4282P_CAPTURE_VOLUME=0 \
  "$CONFIGURE_AUDIO"

grep -qxF -- "-q -c CodecCard cset name=OUT1 Volume 100%" "$AMIXER_LOG"
grep -qxF -- "-q -c CodecCard cset name=IN HPF Switch on" "$AMIXER_LOG"
grep -qxF -- "-q -c CodecCard cset name=DAC12 Enable Switch on" "$AMIXER_LOG"
grep -qxF -- "-q -c CodecCard cset name=OUT2 Volume 100%" "$AMIXER_LOG"
grep -qxF -- "-q -c CodecCard cset name=IN1 Volume 100%" "$AMIXER_LOG"
grep -qxF -- "-q -c CodecCard cset name=IN2 Volume 100%" "$AMIXER_LOG"

printf 'configure_audio_codec tests passed\n'
