#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
INSTALL_ARTEMIS="$REPO_ROOT/build/scripts/install_artemis.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-install-artemis-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
SOURCE_DIR="$WORK_DIR/source"
ASSETS_DIR="$WORK_DIR/assets"
AUDIO_DIR="$WORK_DIR/groovebox-audio"
STUB_DIR="$WORK_DIR/bin"
mkdir -p \
  "$ROOT_DIR/home/tester" \
  "$SOURCE_DIR/src/houston/ui/node_modules" \
  "$SOURCE_DIR/src/houston/ui/dist" \
  "$SOURCE_DIR/src/houston/plugins/meter/bin" \
  "$SOURCE_DIR/src/houston/data/logs" \
  "$SOURCE_DIR/src/btmidi" \
  "$SOURCE_DIR/.git/modules/src/btmidi/objects" \
  "$SOURCE_DIR/.git/modules/src/houston/modules/plugins/btmidi/objects" \
  "$SOURCE_DIR/src/launchpad/ui/node_modules" \
  "$SOURCE_DIR/src/launchpad/ui/dist" \
  "$SOURCE_DIR/src/launchpad/services" \
  "$SOURCE_DIR/src/launchpad/webkiosk/dismiss_extension" \
  "$SOURCE_DIR/src/artemis-fw/venv/bin" \
  "$SOURCE_DIR/src/onscreen-keyboard" \
  "$SOURCE_DIR/src/waveforms" \
  "$SOURCE_DIR/src/guitarix" \
  "$SOURCE_DIR/src/groovebox/ui/node_modules" \
  "$SOURCE_DIR/src/groovebox/ui/dist" \
  "$SOURCE_DIR/src/groovebox/plugins/recorder8" \
  "$SOURCE_DIR/src/groovebox/plugins/sequencer8" \
  "$SOURCE_DIR/src/groovebox/plugins/recorder8/build-arm64/_deps/juce-src" \
  "$SOURCE_DIR/src/groovebox/plugins/sequencer8/build-native/_deps/juce-src" \
  "$SOURCE_DIR/src/groovebox/native/groovebox_jack/build-arm64" \
  "$SOURCE_DIR/src/groovebox/third_party/surge-xt/libs/JUCE" \
  "$SOURCE_DIR/src/cpp-httplib" \
  "$SOURCE_DIR/src/juce" \
  "$SOURCE_DIR/build/cache/secret" \
  "$SOURCE_DIR/build/artifacts/guitarix/nested/debian13" \
  "$SOURCE_DIR/.git/modules/src/groovebox/modules/third_party/surge-xt/objects" \
  "$SOURCE_DIR/.git/modules/src/guitarix/objects" \
  "$SOURCE_DIR/.git/modules/src/cpp-httplib/objects" \
  "$SOURCE_DIR/.git/modules/src/groovebox/modules/plugins/recorder8/objects" \
  "$ASSETS_DIR/houston/dist" \
  "$ASSETS_DIR/launchpad/dist" \
  "$ASSETS_DIR/launchpad/webkiosk" \
  "$ASSETS_DIR/groovebox/dist" \
  "$AUDIO_DIR/bin" \
  "$STUB_DIR"

for script in \
  scripts/runners/update.sh \
  src/houston/main.sh \
  src/launchpad/main.sh \
  src/artemis-fw/main.sh; do
  mkdir -p "$SOURCE_DIR/$(dirname "$script")"
  printf '#!/usr/bin/env sh\nexit 0\n' > "$SOURCE_DIR/$script"
  chmod +x "$SOURCE_DIR/$script"
done
printf '#!/usr/bin/env sh\nexit 0\n' > "$SOURCE_DIR/src/groovebox/main.sh"
mkdir -p "$SOURCE_DIR/src/groovebox/bin" "$SOURCE_DIR/src/groovebox/native/groovebox_jack"
for script in bin/run.sh native/groovebox_jack/build.sh plugins/recorder8/build.sh plugins/sequencer8/build.sh; do
  printf '#!/usr/bin/env sh\nexit 0\n' > "$SOURCE_DIR/src/groovebox/$script"
  chmod +x "$SOURCE_DIR/src/groovebox/$script"
done

printf 'stale Houston dist\n' > "$SOURCE_DIR/src/houston/ui/dist/index.html"
printf 'stale Launchpad dist\n' > "$SOURCE_DIR/src/launchpad/ui/dist/index.html"
printf 'must not copy\n' > "$SOURCE_DIR/src/houston/ui/node_modules/native.node"
printf '#!/usr/bin/env sh\nexit 0\n' > "$SOURCE_DIR/src/houston/plugins/meter/bin/houston_meter_service"
chmod +x "$SOURCE_DIR/src/houston/plugins/meter/bin/houston_meter_service"
for fallback in "$SOURCE_DIR/src/houston/plugins/tuner/bin/houston_tuner_service" \
    "$SOURCE_DIR/src/waveforms/spectrum/bin/Artemis Spectrum" \
    "$SOURCE_DIR/src/waveforms/compressor/bin/Artemis Compressor" \
    "$SOURCE_DIR/src/houston/plugins/recorder8/bin/recorder8"; do
  install -Dm755 "$SOURCE_DIR/src/houston/plugins/meter/bin/houston_meter_service" "$fallback"
done
printf 'must not copy\n' > "$SOURCE_DIR/src/launchpad/ui/node_modules/native.node"
printf 'must not copy\n' > "$SOURCE_DIR/src/artemis-fw/venv/bin/python"
printf 'must not copy\n' > "$SOURCE_DIR/src/btmidi/transmitter.py"
printf 'must not copy\n' > "$SOURCE_DIR/.git/modules/src/btmidi/objects/pack"
printf 'must not copy\n' > "$SOURCE_DIR/.git/modules/src/houston/modules/plugins/btmidi/objects/pack"
printf '#!/usr/bin/env sh\nexit 0\n' > "$SOURCE_DIR/src/launchpad/services/artemis-btmidi"
chmod +x "$SOURCE_DIR/src/launchpad/services/artemis-btmidi"
printf 'must not copy\n' > "$SOURCE_DIR/src/groovebox/third_party/surge-xt/libs/JUCE/CMakeLists.txt"
printf 'must not copy\n' > "$SOURCE_DIR/src/groovebox/plugins/recorder8/build-arm64/_deps/juce-src/CMakeLists.txt"
printf 'must not copy\n' > "$SOURCE_DIR/src/groovebox/plugins/sequencer8/build-native/_deps/juce-src/CMakeLists.txt"
printf 'must not copy\n' > "$SOURCE_DIR/src/groovebox/native/groovebox_jack/build-arm64/groovebox-jack"
printf 'must not copy\n' > "$SOURCE_DIR/src/cpp-httplib/httplib.h"
printf 'must not copy\n' > "$SOURCE_DIR/src/juce/CMakeLists.txt"
printf 'must not copy\n' > "$SOURCE_DIR/src/guitarix/wscript"
printf 'must not copy\n' > "$SOURCE_DIR/build/cache/secret/cache-entry"
printf 'must not copy\n' > "$SOURCE_DIR/build/artifacts/guitarix/nested/debian13/artemis-guitarix.deb"
printf 'must not copy\n' > "$SOURCE_DIR/.git/modules/src/groovebox/modules/third_party/surge-xt/objects/pack"
printf 'must not copy\n' > "$SOURCE_DIR/.git/modules/src/guitarix/objects/pack"
printf 'must not copy\n' > "$SOURCE_DIR/.git/modules/src/cpp-httplib/objects/pack"
printf 'retain plugin history\n' > "$SOURCE_DIR/.git/modules/src/groovebox/modules/plugins/recorder8/objects/pack"
printf 'prepared Houston dist\n' > "$ASSETS_DIR/houston/dist/index.html"
printf 'prepared Launchpad dist\n' > "$ASSETS_DIR/launchpad/dist/index.html"
for suffix in js css; do
  printf 'stale keyboard\n' > "$SOURCE_DIR/src/launchpad/webkiosk/dismiss_extension/onscreen-keyboard.$suffix"
  printf 'prepared keyboard\n' > "$ASSETS_DIR/launchpad/webkiosk/onscreen-keyboard.$suffix"
done
printf 'prepared Groovebox dist\n' > "$ASSETS_DIR/groovebox/dist/index.html"
for executable in recorder8 sequencer8; do
  printf '#!/usr/bin/env sh\nexit 0\n' > "$AUDIO_DIR/bin/$executable"
  chmod +x "$AUDIO_DIR/bin/$executable"
done
cat > "$AUDIO_DIR/manifest.env" <<'EOF_AUDIO'
format=artemis-groovebox-audio-v1
architecture=arm64
build_mode=native-arm64
required_glibc_version=2.38
groovebox_commit=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
recorder8_commit=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
sequencer8_commit=cccccccccccccccccccccccccccccccccccccccc
juce_commit=dddddddddddddddddddddddddddddddddddddddd
EOF_AUDIO
audio_sha256="$(cd "$AUDIO_DIR" && find bin -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}')"
printf 'artifact_sha256=%s\n' "$audio_sha256" >> "$AUDIO_DIR/manifest.env"
cat > "$ASSETS_DIR/houston/manifest.env" <<'EOF_HOUSTON'
format=artemis-app-assets-v1
app=houston
input_sha256=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
dist_sha256=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
node_version=20.19.2
npm_version=9.2.0
EOF_HOUSTON
cat > "$ASSETS_DIR/launchpad/manifest.env" <<'EOF_LAUNCHPAD'
format=artemis-app-assets-v1
app=launchpad
input_sha256=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc
dist_sha256=dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd
node_version=20.19.2
npm_version=9.2.0
EOF_LAUNCHPAD
cat > "$ASSETS_DIR/groovebox/manifest.env" <<'EOF_GROOVEBOX'
format=artemis-app-assets-v1
app=groovebox
input_sha256=eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee
dist_sha256=ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
node_version=20.19.2
npm_version=9.2.0
EOF_GROOVEBOX

cat > "$STUB_DIR/id" <<'EOF_ID'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF_ID
chmod +x "$STUB_DIR/id"

cat > "$STUB_DIR/git" <<'EOF_GIT'
#!/usr/bin/env bash
case "${2:-}" in
  */src/artemis-fw) commit=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa ;;
  */src/houston) commit=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb ;;
  */src/houston/plugins/meter) commit=cccccccccccccccccccccccccccccccccccccccc ;;
  */src/groovebox/plugins/recorder8) commit=dddddddddddddddddddddddddddddddddddddddd ;;
  */src/launchpad) commit=eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee ;;
  */src/onscreen-keyboard) commit=ffffffffffffffffffffffffffffffffffffffff ;;
  */src/waveforms) commit=1111111111111111111111111111111111111111 ;;
  *) exit 1 ;;
esac
if [ "${4:-}" = "--show-toplevel" ]; then
  printf '%s\n' "$2"
  exit 0
fi
printf '%s\n' "$commit"
EOF_GIT
chmod +x "$STUB_DIR/git"

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF_CHROOT'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
case "${1:-}" in
  chown)
    exit 0
    ;;
  /bin/bash)
    # Symlink/chmod behavior is covered by image validation; this fixture is
    # concerned with host-side copy and prepared-asset overlay boundaries.
    exit 0
    ;;
  *)
    printf 'unexpected chroot command: %s\n' "$*" >&2
    exit 1
    ;;
esac
EOF_CHROOT
chmod +x "$CHROOT_STUB"

# A reused input image can contain an older installation.
mkdir -p "$ROOT_DIR/usr/bin" "$ROOT_DIR/etc/artemis"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_REPO_ROOT="$SOURCE_DIR" \
  ARTEMIS_IMAGE_USER=tester \
  ARTEMIS_APP_ASSETS_DIR="$ASSETS_DIR" \
  ARTEMIS_GROOVEBOX_AUDIO_ARTIFACTS="$AUDIO_DIR" \
  "$INSTALL_ARTEMIS" "$ROOT_DIR"

APP_ROOT="$ROOT_DIR/home/tester/artemis-os"
grep -qF 'prepared Houston dist' "$APP_ROOT/src/houston/ui/dist/index.html"
grep -qF 'prepared Launchpad dist' "$APP_ROOT/src/launchpad/ui/dist/index.html"
for suffix in js css; do
  cmp "$ASSETS_DIR/launchpad/webkiosk/onscreen-keyboard.$suffix" \
    "$APP_ROOT/src/launchpad/webkiosk/dismiss_extension/onscreen-keyboard.$suffix"
done
grep -qF 'prepared Groovebox dist' "$APP_ROOT/src/groovebox/ui/dist/index.html"
grep -qF 'app=houston' "$ROOT_DIR/etc/artemis/app-assets/houston.manifest"
grep -qF 'app=launchpad' "$ROOT_DIR/etc/artemis/app-assets/launchpad.manifest"
grep -qF 'app=groovebox' "$ROOT_DIR/etc/artemis/app-assets/groovebox.manifest"
test -f "$APP_ROOT/src/groovebox/plugins/recorder8/CMakeLists.txt" || test -x "$APP_ROOT/src/groovebox/plugins/recorder8/build.sh"
test -x "$APP_ROOT/src/groovebox/plugins/sequencer8/build.sh"
test -x "$ROOT_DIR/usr/bin/recorder8"
test -x "$ROOT_DIR/usr/bin/sequencer8"
grep -qxF 'installed=1' "$ROOT_DIR/etc/artemis/groovebox-audio.env"
grep -qxF 'build_mode=native-arm64' "$ROOT_DIR/etc/artemis/groovebox-audio.env"
grep -qxF 'required_glibc_version=2.38' "$ROOT_DIR/etc/artemis/groovebox-audio.env"
grep -qF '"artemis-fw": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"' "$ROOT_DIR/etc/artemis/build-commits.json"
grep -qF '"meter": "cccccccccccccccccccccccccccccccccccccccc"' "$ROOT_DIR/etc/artemis/build-commits.json"
grep -qF '"waveforms": "1111111111111111111111111111111111111111"' "$ROOT_DIR/etc/artemis/build-commits.json"
test -x "$APP_ROOT/update.sh"
test ! -e "$APP_ROOT/src/launchpad/services/artemis-btmidi"

for excluded in \
  "$APP_ROOT/src/houston/ui/node_modules" \
  "$APP_ROOT/src/launchpad/ui/node_modules" \
  "$APP_ROOT/src/artemis-fw/venv" \
  "$APP_ROOT/src/btmidi" \
  "$APP_ROOT/.git/modules/src/btmidi" \
  "$APP_ROOT/.git/modules/src/houston/modules/plugins/btmidi" \
  "$APP_ROOT/src/groovebox/ui/node_modules" \
  "$APP_ROOT/src/groovebox/third_party" \
  "$APP_ROOT/src/groovebox/plugins/recorder8/build-arm64" \
  "$APP_ROOT/src/groovebox/plugins/sequencer8/build-native" \
  "$APP_ROOT/src/groovebox/native/groovebox_jack/build-arm64" \
  "$APP_ROOT/src/cpp-httplib" \
  "$APP_ROOT/src/juce" \
  "$APP_ROOT/src/guitarix" \
  "$APP_ROOT/build/cache" \
  "$APP_ROOT/build/artifacts/guitarix"; do
  [ ! -e "$excluded" ] || {
    printf 'install_artemis test failed: excluded path was copied: %s\n' "$excluded" >&2
    exit 1
  }
done

# A rebuild that deliberately switches to chroot UI compilation must not
# inherit prebuilt manifests from the input image.
PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_REPO_ROOT="$SOURCE_DIR" \
  ARTEMIS_IMAGE_USER=tester \
  ARTEMIS_APP_ASSETS_DIR= \
  "$INSTALL_ARTEMIS" "$ROOT_DIR"
[ ! -e "$ROOT_DIR/etc/artemis/app-assets" ]

# Direct installer invocation must also reject credential mode.
if PATH="$STUB_DIR:$PATH" ARTEMIS_REPO_ROOT="$SOURCE_DIR" ARTEMIS_IMAGE_USER=tester \
  ARTEMIS_ENABLE_GITHUB_SSH=1 "$INSTALL_ARTEMIS" "$ROOT_DIR" > "$WORK_DIR/credentials.log" 2>&1; then
  exit 1
fi
grep -qF 'GitHub SSH credentials cannot be included in any build' "$WORK_DIR/credentials.log"
printf 'install_artemis prepared asset and exclusion test passed\n'

printf 'juce_version_8_0_8' >> "$SOURCE_DIR/src/houston/plugins/meter/bin/houston_meter_service"
if PATH="$STUB_DIR:$PATH" ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" ARTEMIS_REPO_ROOT="$SOURCE_DIR" ARTEMIS_IMAGE_USER=tester "$INSTALL_ARTEMIS" "$ROOT_DIR" >"$WORK_DIR/obsolete.log" 2>&1; then
  exit 1
fi
grep -qF 'JUCE 8 binary rejected' "$WORK_DIR/obsolete.log"
