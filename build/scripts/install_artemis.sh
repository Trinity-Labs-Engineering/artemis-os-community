#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: install_artemis.sh ROOT_DIR

Copies this repository into the mounted image and creates the transitional
/home/<user> symlinks used by the Phase 1 Lite bring-up. Git metadata and SSH credential directories are never included in images.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root
require_cmd rsync

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_HOME="/home/$IMAGE_USER"
APP_ROOT="$IMAGE_HOME/artemis-os"
ENABLE_GITHUB_SSH="${ARTEMIS_ENABLE_GITHUB_SSH:-0}"
APP_ASSETS_DIR="${ARTEMIS_APP_ASSETS_DIR:-}"
GROOVEBOX_AUDIO_ARTIFACTS="${ARTEMIS_GROOVEBOX_AUDIO_ARTIFACTS:-}"
JUCE_SERVICE_ARTIFACTS="${ARTEMIS_JUCE_SERVICE_ARTIFACTS:-}"

validate_user_name "$IMAGE_USER"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -d "$REPO_ROOT" ] || die "repo root not found: $REPO_ROOT"
[ "$ENABLE_GITHUB_SSH" = "0" ] || die "GitHub SSH credentials cannot be included in any build"
check_audio_input() {
  [ -x "$1" ] || die "missing audio executable: $1"
  if LC_ALL=C grep -aqE 'JUCE v8[.]|juce_version_8_' "$1"; then
    die "JUCE 8 binary rejected: $1"
  fi
}
if [ -n "$JUCE_SERVICE_ARTIFACTS" ]; then
  [ -d "$JUCE_SERVICE_ARTIFACTS" ] || die "JUCE service artifacts not found: $JUCE_SERVICE_ARTIFACTS"
  [ -f "$JUCE_SERVICE_ARTIFACTS/manifest.env" ] || die "JUCE service artifact manifest is missing"
  grep -qxF 'format=artemis-juce-services-v1' "$JUCE_SERVICE_ARTIFACTS/manifest.env" || die "unsupported JUCE service artifact format"
  grep -qxF 'architecture=arm64' "$JUCE_SERVICE_ARTIFACTS/manifest.env" || die "JUCE service artifacts are not ARM64"
  for executable in houston_tuner_service artemis-spectrum artemis-compressor houston_meter_service; do
    check_audio_input "$JUCE_SERVICE_ARTIFACTS/bin/$executable"
  done
  expected_service_sha256="$(sed -n 's/^artifact_sha256=//p' "$JUCE_SERVICE_ARTIFACTS/manifest.env")"
  actual_service_sha256="$(cd "$JUCE_SERVICE_ARTIFACTS" && find bin -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}')"
  [ "${#expected_service_sha256}" -eq 64 ] && [ "$actual_service_sha256" = "$expected_service_sha256" ] || die "JUCE service artifact checksum does not match its manifest"
fi
if [ -n "$APP_ASSETS_DIR" ]; then
  [ -d "$APP_ASSETS_DIR" ] || die "prepared application assets not found: $APP_ASSETS_DIR"
  for app_name in houston launchpad groovebox; do
    [ -f "$APP_ASSETS_DIR/$app_name/dist/index.html" ] ||
      die "prepared $app_name UI is missing dist/index.html"
    [ -f "$APP_ASSETS_DIR/$app_name/manifest.env" ] ||
      die "prepared $app_name UI manifest is missing"
  done
  for suffix in js css; do
    [ -s "$APP_ASSETS_DIR/launchpad/webkiosk/onscreen-keyboard.$suffix" ] ||
      die "prepared Launchpad keyboard is missing onscreen-keyboard.$suffix"
  done
fi
if [ -n "$GROOVEBOX_AUDIO_ARTIFACTS" ]; then
  [ -d "$GROOVEBOX_AUDIO_ARTIFACTS" ] ||
    die "Groovebox audio artifacts not found: $GROOVEBOX_AUDIO_ARTIFACTS"
  [ -f "$GROOVEBOX_AUDIO_ARTIFACTS/manifest.env" ] ||
    die "Groovebox audio artifact manifest is missing"
  grep -qxF 'format=artemis-groovebox-audio-v1' \
    "$GROOVEBOX_AUDIO_ARTIFACTS/manifest.env" ||
    die "unsupported Groovebox audio artifact format"
  grep -qxF 'architecture=arm64' "$GROOVEBOX_AUDIO_ARTIFACTS/manifest.env" ||
    die "Groovebox audio artifacts are not ARM64"
  for executable in recorder8 sequencer8; do
    check_audio_input "$GROOVEBOX_AUDIO_ARTIFACTS/bin/$executable"
  done
  require_cmd sha256sum
  expected_audio_sha256="$(sed -n 's/^artifact_sha256=//p' \
    "$GROOVEBOX_AUDIO_ARTIFACTS/manifest.env")"
  actual_audio_sha256="$(cd "$GROOVEBOX_AUDIO_ARTIFACTS" && {
    find bin -type f -print0 |
      LC_ALL=C sort -z |
      xargs -0 sha256sum
  } | sha256sum | awk '{print $1}')"
  [ "${#expected_audio_sha256}" -eq 64 ] &&
    [ "$actual_audio_sha256" = "$expected_audio_sha256" ] ||
    die "Groovebox audio artifact checksum does not match its manifest"
fi

for required in src/houston src/launchpad src/artemis-fw src/groovebox; do
  [ -e "$REPO_ROOT/$required" ] || die "missing $required; run scripts/bootstrap.sh before building the image"
done
if [ -z "$JUCE_SERVICE_ARTIFACTS" ]; then
  for fallback in "$REPO_ROOT/src/houston/plugins/meter/bin/houston_meter_service" \
    "$REPO_ROOT/src/houston/plugins/tuner/bin/houston_tuner_service" \
    "$REPO_ROOT/src/waveforms/spectrum/bin/Artemis Spectrum" \
    "$REPO_ROOT/src/waveforms/compressor/bin/Artemis Compressor"; do
    check_audio_input "$fallback"
  done
fi
if [ -z "$GROOVEBOX_AUDIO_ARTIFACTS" ]; then
  check_audio_input "$REPO_ROOT/src/houston/plugins/recorder8/bin/recorder8"
fi

log "copying Artemis source tree to $APP_ROOT"
mkdir -p "$ROOT_DIR$APP_ROOT"
rsync_args=(-a --delete --delete-excluded)
if [ "$ENABLE_GITHUB_SSH" = "0" ]; then
  rsync_args+=(--exclude '.git' --exclude '.git/')
fi
if [ -n "$JUCE_SERVICE_ARTIFACTS" ]; then
  rsync_args+=(--exclude 'src/houston/plugins/tuner/bin/' --exclude 'src/houston/plugins/meter/bin/'
               --exclude 'src/waveforms/spectrum/bin/' --exclude 'src/waveforms/compressor/bin/')
fi
if [ -n "$GROOVEBOX_AUDIO_ARTIFACTS" ]; then
  rsync_args+=(--exclude 'src/houston/plugins/recorder8/bin/')
fi
rsync_args+=(
  --exclude 'src/groovebox/data/samples/'
  --exclude 'src/groovebox/data/kits/'
  --exclude 'src/groovebox/data/previews/'
  --exclude 'src/houston/data/groovebox/'
  --exclude '.ssh/'
  --exclude '.codex'
  --exclude 'prompts/'
  --exclude '.env'
  --exclude 'node_modules/'
  --exclude '.venv/'
  --exclude 'src/artemis-fw/venv/'
  # Groovebox remains editable, including recorder8 and sequencer8.
  # SurgeXT, cpp-httplib, and every
  # JUCE checkout are host-build-only inputs and never ship as source.
  --exclude 'src/groovebox/third_party/'
  --exclude 'src/groovebox/native/groovebox_jack/build-*/'
  --exclude 'src/groovebox/plugins/recorder8/build*/'
  --exclude 'src/groovebox/plugins/sequencer8/build*/'
  --exclude 'src/groovebox/ui/dist/'
  # Discard artifacts left by a build made before receiver retirement.
  --exclude 'artemis-btmidi*'
  --exclude '*btmidi*.sh'
  --exclude 'btmidi_client.py'
  --exclude 'bluetooth_midi.py'
  --exclude 'src/btmidi/'
  --exclude '.git/modules/src/btmidi/'
  --exclude '.git/modules/src/houston/modules/plugins/btmidi/'
  --exclude 'src/cpp-httplib/'
  --exclude 'src/juce/'
  # Older build checkouts may still contain the retired plugin.
  # Guitarix and Surge are package-only image inputs. Never copy either source
  # checkout or its nested Git object database into development images.
  --exclude 'src/guitarix/'
  --exclude '.git/modules/src/guitarix/'
  --exclude '.git/modules/src/groovebox/modules/third_party/surge-xt/'
  --exclude '.git/modules/src/cpp-httplib/'
  --exclude '.git/modules/src/juce/'
  --exclude '__pycache__/'
  --exclude 'src/houston/ui/dist/'
  --exclude 'src/houston/data/logs/'
  --exclude 'src/launchpad/ui/dist/'
  --exclude 'src/launchpad/webkiosk/dismiss_extension/onscreen-keyboard.js'
  --exclude 'src/launchpad/webkiosk/dismiss_extension/onscreen-keyboard.css'
  --exclude 'build/base-image/'
  --exclude 'build/cache/'
  --exclude 'build/artifacts/guitarix/'
  --exclude 'build/artifacts/surge/'
  --exclude 'build/keyring/'
  --exclude 'build/rauc-manual-*/'
  --exclude 'build/work/'
  --exclude 'build/output/'
  --exclude '*.raucb'
  --exclude '*.ext4'
  --exclude '*.img'
)
rsync "${rsync_args[@]}" "$REPO_ROOT/" "$ROOT_DIR$APP_ROOT/"
# Launchpad invokes this legacy path on installed devices.
ln -sfn scripts/runners/update.sh "$ROOT_DIR$APP_ROOT/update.sh"


install -d -m 0755 "$ROOT_DIR/etc/artemis"
if [ -f "$REPO_ROOT/src/juce/LICENSE.md" ]; then
  install -Dm644 "$REPO_ROOT/src/juce/LICENSE.md" "$ROOT_DIR$APP_ROOT/COPYING/JUCE-LICENSE.md"
fi
if [ -n "$JUCE_SERVICE_ARTIFACTS" ]; then
  log "installing freshly built ARM64 tuner, Spectrum, and meter services"
  install -d -m 0755 \
    "$ROOT_DIR$APP_ROOT/src/houston/plugins/tuner/bin" \
    "$ROOT_DIR$APP_ROOT/src/houston/plugins/meter/bin" \
    "$ROOT_DIR$APP_ROOT/src/waveforms/spectrum/bin"
  install -m 0755 "$JUCE_SERVICE_ARTIFACTS/bin/houston_tuner_service" "$ROOT_DIR$APP_ROOT/src/houston/plugins/tuner/bin/"
  install -m 0755 "$JUCE_SERVICE_ARTIFACTS/bin/houston_meter_service" "$ROOT_DIR$APP_ROOT/src/houston/plugins/meter/bin/"
  install -Dm755 "$JUCE_SERVICE_ARTIFACTS/bin/artemis-compressor" "$ROOT_DIR$APP_ROOT/src/waveforms/compressor/bin/Artemis Compressor"
  install -m 0755 "$JUCE_SERVICE_ARTIFACTS/bin/artemis-spectrum" "$ROOT_DIR$APP_ROOT/src/waveforms/spectrum/bin/Artemis Spectrum"
  install -m 0644 "$JUCE_SERVICE_ARTIFACTS/manifest.env" "$ROOT_DIR/etc/artemis/juce-services.env"
else
  printf 'installed=0\nreason=not-provided\n' > "$ROOT_DIR/etc/artemis/juce-services.env"
fi

# Preserve the exact source graph before release-image copies discard Git
# metadata. Development images still read live HEADs and use this only as a
# fallback for a component whose repository metadata is unavailable.
build_commits_complete=1
build_commit_entries=()
for component in \
  "artemis-fw:src/artemis-fw" \
  "houston:src/houston" \
  "meter:src/houston/plugins/meter" \
  "recorder8:src/groovebox/plugins/recorder8" \
  "launchpad:src/launchpad" \
  "onscreen-keyboard:src/onscreen-keyboard" \
  "waveforms:src/waveforms"
do
  component_name="${component%%:*}"
  component_path="${component#*:}"
  component_commit=""
  component_root=""
  if [ -d "$REPO_ROOT/$component_path" ]; then
    component_root="$(git -C "$REPO_ROOT/$component_path" rev-parse --show-toplevel 2>/dev/null || true)"
    expected_component_root="$(cd "$REPO_ROOT/$component_path" && pwd -P)"
    if [ "$component_root" = "$expected_component_root" ]; then
      component_commit="$(git -C "$component_root" rev-parse --verify 'HEAD^{commit}' 2>/dev/null || true)"
    fi
  fi
  case "$component_commit" in
    ''|*[!0-9a-f]* ) build_commits_complete=0 ;;
    * )
      [ "${#component_commit}" -eq 40 ] || [ "${#component_commit}" -eq 64 ] || build_commits_complete=0
      build_commit_entries+=("$component_name:$component_commit")
      ;;
  esac
done

build_commit_manifest="$ROOT_DIR/etc/artemis/build-commits.json"
if [ "$build_commits_complete" = 1 ] && [ "${#build_commit_entries[@]}" -eq 7 ]; then
  {
    printf '{\n  "format": 1,\n  "commits": {\n'
    for entry_index in "${!build_commit_entries[@]}"; do
      entry="${build_commit_entries[$entry_index]}"
      entry_name="${entry%%:*}"
      entry_commit="${entry#*:}"
      separator=','
      [ "$entry_index" -lt 6 ] || separator=''
      printf '    "%s": "%s"%s\n' "$entry_name" "$entry_commit" "$separator"
    done
    printf '  }\n}\n'
  } > "$build_commit_manifest"
  chmod 0644 "$build_commit_manifest"
else
  rm -f "$build_commit_manifest"
  log "source commit manifest unavailable; Launchpad will require live Git metadata for its build hash"
fi

if [ -n "$GROOVEBOX_AUDIO_ARTIFACTS" ]; then
  log "installing ARM64 recorder8 and sequencer8 JUCE artifacts"
  install -d -m 0755 "$ROOT_DIR/usr/bin" "$ROOT_DIR$APP_ROOT/src/houston/plugins/recorder8/bin"
  ln -sfn /usr/bin/recorder8 "$ROOT_DIR$APP_ROOT/src/houston/plugins/recorder8/bin/recorder8"
  install -m 0755 \
    "$GROOVEBOX_AUDIO_ARTIFACTS/bin/recorder8" \
    "$GROOVEBOX_AUDIO_ARTIFACTS/bin/sequencer8" \
    "$ROOT_DIR/usr/bin/"
  rm -rf \
    "$ROOT_DIR/usr/lib/lv2/recorder8.lv2" \
    "$ROOT_DIR/usr/lib/lv2/sequencer8.lv2" \
    "$ROOT_DIR/usr/lib/vst3/recorder8.vst3" \
    "$ROOT_DIR/usr/lib/vst3/sequencer8.vst3"
  {
    printf 'installed=1\n'
    sed -n '/^\(format\|architecture\|build_mode\|required_glibc_version\|groovebox_commit\|recorder8_commit\|sequencer8_commit\|juce_commit\|artifact_sha256\|recorder8_sha256\|sequencer8_sha256\|juce_path\|recipe\|compiler\|release_flags\)=/p' \
      "$GROOVEBOX_AUDIO_ARTIFACTS/manifest.env"
  } > "$ROOT_DIR/etc/artemis/groovebox-audio.env"
else
  rm -f "$ROOT_DIR/usr/bin/recorder8" "$ROOT_DIR/usr/bin/sequencer8"
  rm -rf \
    "$ROOT_DIR/usr/lib/lv2/recorder8.lv2" \
    "$ROOT_DIR/usr/lib/lv2/sequencer8.lv2" \
    "$ROOT_DIR/usr/lib/vst3/recorder8.vst3" \
    "$ROOT_DIR/usr/lib/vst3/sequencer8.vst3"
  printf 'installed=0\nreason=not-provided\n' > "$ROOT_DIR/etc/artemis/groovebox-audio.env"
fi

if [ -n "$APP_ASSETS_DIR" ]; then
  log "installing prepared Houston, Launchpad, and Groovebox UI assets"
  for app_name in houston launchpad groovebox; do
    target_dist="$ROOT_DIR$APP_ROOT/src/$app_name/ui/dist"
    rm -rf "$target_dist"
    mkdir -p "$target_dist"
    rsync -a --delete "$APP_ASSETS_DIR/$app_name/dist/" "$target_dist/"
  done
  target_extension="$ROOT_DIR$APP_ROOT/src/launchpad/webkiosk/dismiss_extension"
  install -d -m 0755 "$target_extension"
  for suffix in js css; do
    install -m 0644 "$APP_ASSETS_DIR/launchpad/webkiosk/onscreen-keyboard.$suffix" \
      "$target_extension/onscreen-keyboard.$suffix"
  done
  rm -rf "$ROOT_DIR/etc/artemis/app-assets"
  install -d -m 0755 "$ROOT_DIR/etc/artemis/app-assets"
  install -m 0644 \
    "$APP_ASSETS_DIR/houston/manifest.env" \
    "$ROOT_DIR/etc/artemis/app-assets/houston.manifest"
  install -m 0644 \
    "$APP_ASSETS_DIR/launchpad/manifest.env" \
    "$ROOT_DIR/etc/artemis/app-assets/launchpad.manifest"
  install -m 0644 \
    "$APP_ASSETS_DIR/groovebox/manifest.env" \
    "$ROOT_DIR/etc/artemis/app-assets/groovebox.manifest"
else
  rm -rf "$ROOT_DIR/etc/artemis/app-assets"
fi

"$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "$APP_ROOT"

"$CHROOT" "$ROOT_DIR" /bin/bash -lc "
set -euo pipefail
ln -sfn '$APP_ROOT/src/houston' '$IMAGE_HOME/houston'
ln -sfn '$APP_ROOT/src/launchpad' '$IMAGE_HOME/launchpad'
ln -sfn '$APP_ROOT/src/artemis-fw' '$IMAGE_HOME/artemis-fw'
ln -sfn '$APP_ROOT/src/groovebox' '$IMAGE_HOME/groovebox'
chown -h '$IMAGE_USER:$IMAGE_USER' '$IMAGE_HOME/houston' '$IMAGE_HOME/launchpad' '$IMAGE_HOME/artemis-fw' '$IMAGE_HOME/groovebox'
chmod +x '$APP_ROOT/update.sh'
chmod +x '$IMAGE_HOME/houston/main.sh' '$IMAGE_HOME/houston/start_houston' '$IMAGE_HOME/houston/bin/'*.sh
chmod +x '$IMAGE_HOME/launchpad/main.sh' '$IMAGE_HOME/launchpad/start_launchpad.sh' '$IMAGE_HOME/launchpad/bin/'*.sh '$IMAGE_HOME/launchpad/lib/'*.sh
chmod +x '$IMAGE_HOME/artemis-fw/main.sh' '$IMAGE_HOME/artemis-fw/tools/'*.sh 2>/dev/null || true
chmod +x '$IMAGE_HOME/groovebox/main.sh' '$IMAGE_HOME/groovebox/bin/'*.sh '$IMAGE_HOME/groovebox/native/groovebox_jack/build.sh' '$IMAGE_HOME/groovebox/plugins/recorder8/build.sh' '$IMAGE_HOME/groovebox/plugins/sequencer8/build.sh'
"

log "installed Artemis source and transitional symlinks"
