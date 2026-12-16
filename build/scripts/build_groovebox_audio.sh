#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(cd "$SCRIPT_DIR/../.." && pwd -P)}"
SOURCE_LOCK="${ARTEMIS_SOURCE_LOCK:-$REPO_ROOT/build/config/source-lock.env}"
ARCH="${1:-arm64}"
OUTPUT_DIR="${2:-$REPO_ROOT/build/work/groovebox-audio/artifacts/$ARCH}"
ARTIFACT_SOURCE="${3:-build}"

die() {
  printf '[artemis-build] Groovebox audio build failed: %s\n' "$*" >&2
  exit 1
}

case "$ARCH" in
  arm64|aarch64) ;;
  *) die "image artifacts must target arm64 (got $ARCH)" ;;
esac
case "$ARTIFACT_SOURCE" in
  build|--use-prebuilt-plugins) ;;
  *) die "unsupported artifact source: $ARTIFACT_SOURCE" ;;
esac

[ "$(uname -s)" = Linux ] ||
  die "Linux ARM64 image artifacts require a Linux host; on macOS use src/groovebox/main.sh audio-build native"
HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
  aarch64|arm64)
    BUILD_MODE=native-arm64
    ;;
  x86_64|amd64)
    BUILD_MODE=cross-arm64
    ;;
  *)
    die "unsupported build host architecture: $HOST_ARCH"
    ;;
esac
BUILD_ROOT="${ARTEMIS_GROOVEBOX_AUDIO_BUILD_DIR:-$REPO_ROOT/build/work/groovebox-audio/$BUILD_MODE}"
[ -f "$SOURCE_LOCK" ] || die "source lock not found: $SOURCE_LOCK"
# shellcheck disable=SC1090
. "$SOURCE_LOCK"
. "$SCRIPT_DIR/audio_manifest.sh"

for command_name in git file readelf sha256sum; do
  command -v "$command_name" >/dev/null 2>&1 || die "required command not found: $command_name"
done
if [ "$ARTIFACT_SOURCE" = build ]; then
  for command_name in cmake ninja; do
    command -v "$command_name" >/dev/null 2>&1 || die "required command not found: $command_name"
  done
  if [ "$BUILD_MODE" = cross-arm64 ]; then
    command -v aarch64-linux-gnu-g++ >/dev/null 2>&1 ||
      die "aarch64-linux-gnu-g++ is required for the ARM64 cross-build"
  fi
fi

JUCE_SOURCE_DIR="${JUCE_SOURCE_DIR:-$REPO_ROOT/src/juce}"
[ "$(realpath "$JUCE_SOURCE_DIR")" = "$(realpath "$REPO_ROOT/src/juce")" ] || die "use the pinned src/juce checkout"
"$SCRIPT_DIR/ensure_juce.sh" "$REPO_ROOT" "$ARTEMIS_LOCK_JUCE_COMMIT"
[ -f "$JUCE_SOURCE_DIR/CMakeLists.txt" ] ||
  die "JUCE source is missing at $JUCE_SOURCE_DIR"
juce_commit="$(git -C "$JUCE_SOURCE_DIR" rev-parse HEAD 2>/dev/null || true)"
[ "$juce_commit" = "$ARTEMIS_LOCK_JUCE_COMMIT" ] ||
  die "JUCE source is at ${juce_commit:-an unknown revision}, expected $ARTEMIS_LOCK_JUCE_COMMIT (7.0.12)"

GROOVEBOX_SOURCE="${ARTEMIS_GROOVEBOX_SOURCE:-$REPO_ROOT/src/groovebox}"
groovebox_commit="$(git -C "$GROOVEBOX_SOURCE" rev-parse HEAD 2>/dev/null || true)"
[ "$groovebox_commit" = "$ARTEMIS_LOCK_GROOVEBOX_COMMIT" ] ||
  die "Groovebox source is at ${groovebox_commit:-an unknown revision}, expected $ARTEMIS_LOCK_GROOVEBOX_COMMIT"
for plugin_name in recorder8 sequencer8; do
  plugin_source="$GROOVEBOX_SOURCE/plugins/$plugin_name"
  [ -f "$plugin_source/CMakeLists.txt" ] || die "$plugin_name CMake source is missing"
  [ -f "$plugin_source/cmake/linux-aarch64.cmake" ] ||
    die "$plugin_name ARM64 toolchain is missing"
  plugin_commit="$(git -C "$plugin_source" rev-parse HEAD 2>/dev/null || true)"
  if [ "$plugin_name" = recorder8 ]; then
    expected_plugin_commit="$ARTEMIS_LOCK_RECORDER8_COMMIT"
  else
    expected_plugin_commit="$ARTEMIS_LOCK_SEQUENCER8_COMMIT"
  fi
  [ "$plugin_commit" = "$expected_plugin_commit" ] ||
    die "$plugin_name source is at ${plugin_commit:-an unknown revision}, expected $expected_plugin_commit"
done

if [ "$ARTIFACT_SOURCE" = --use-prebuilt-plugins ]; then
  recorder_executable="${ARTEMIS_PREBUILT_RECORDER8:-$REPO_ROOT/src/houston/plugins/recorder8/bin/recorder8}"
  sequencer_executable="${ARTEMIS_PREBUILT_SEQUENCER8:-$GROOVEBOX_SOURCE/plugins/sequencer8/build-arm64/sequencer8_artefacts/Release/Standalone/sequencer8}"
  artifact_build_mode=prebuilt-checkout
  printf '[artemis-build] staging prebuilt recorder8 and sequencer8 ARM64 binaries\n'
else
  mkdir -p "$BUILD_ROOT"
  if [ "$BUILD_MODE" = native-arm64 ]; then
    printf '[artemis-build] building recorder8 and sequencer8 natively on the ARM64 host\n'
  else
    printf '[artemis-build] cross-building recorder8 and sequencer8 for ARM64 with the target sysroot\n'
  fi
  for plugin_name in recorder8 sequencer8; do
    plugin_source="$GROOVEBOX_SOURCE/plugins/$plugin_name"
    plugin_build="$BUILD_ROOT/$plugin_name"
    cmake_args=(
      -S "$plugin_source"
      -B "$plugin_build"
      -G Ninja
      -DCMAKE_BUILD_TYPE=Release
      -DJUCE_SOURCE_DIR="$JUCE_SOURCE_DIR"
      -D"${plugin_name^^}_BUILD_TESTS=OFF"
    )
    if [ "$BUILD_MODE" = cross-arm64 ]; then
      cmake_args+=(
        -DCMAKE_TOOLCHAIN_FILE="$plugin_source/cmake/linux-aarch64.cmake"
        -DPI_SYSROOT="${GROOVEBOX_ARM64_SYSROOT:-${ARM_SYSROOT:-${PI_SYSROOT:-/opt/pi-sysroot}}}"
      )
    fi
    cmake "${cmake_args[@]}"
    cmake --build "$plugin_build" --parallel "${ARTEMIS_GROOVEBOX_BUILD_JOBS:-8}" --target "${plugin_name}_Standalone"
  done
  recorder_executable="$BUILD_ROOT/recorder8/recorder8_artefacts/Release/Standalone/recorder8"
  sequencer_executable="$BUILD_ROOT/sequencer8/sequencer8_artefacts/Release/Standalone/sequencer8"
  artifact_build_mode="$BUILD_MODE"
fi

for executable in \
  "$recorder_executable" \
  "$sequencer_executable"; do
  [ -x "$executable" ] || die "expected executable was not built: $executable"
  if LC_ALL=C grep -aqE 'JUCE v8[.]|juce_version_8_' "$executable"; then
    die "JUCE 8 binary rejected. Rebuild the plugin against the locked JUCE checkout."
  fi
  file "$executable" | grep -Eq 'ARM aarch64|ARM64' ||
    die "expected an ARM64 executable: $executable"
done

# The locked Raspberry Pi OS Trixie image provides glibc 2.41. Native ARM64
# builds are valid only when their requested glibc ABI does not exceed it.
TARGET_GLIBC_VERSION="${ARTEMIS_GROOVEBOX_TARGET_GLIBC_VERSION:-2.41}"
required_glibc_version="$({
  readelf --version-info "$recorder_executable"
  readelf --version-info "$sequencer_executable"
} | grep -oE 'GLIBC_[0-9]+(\.[0-9]+)+' | sed 's/GLIBC_//' | sort -V | tail -n1)"
[ -n "$required_glibc_version" ] || die "could not determine the audio clients' required glibc version"
if [ "$(printf '%s\n%s\n' "$required_glibc_version" "$TARGET_GLIBC_VERSION" | sort -V | tail -n1)" != "$TARGET_GLIBC_VERSION" ]; then
  die "audio clients require glibc $required_glibc_version, but the locked image provides $TARGET_GLIBC_VERSION; use a synced target sysroot"
fi
output_parent="$(dirname "$OUTPUT_DIR")"
mkdir -p "$output_parent"
OUTPUT_DIR="$(realpath -m -- "$OUTPUT_DIR")"
case "$OUTPUT_DIR" in
  "$REPO_ROOT/build/work/groovebox-audio/artifacts/"*|"$REPO_ROOT/build/cache/groovebox-audio/"*) ;;
  *) die "artifact output must be below the Groovebox audio work or cache directory" ;;
esac
staging_dir="$(mktemp -d "$output_parent/.groovebox-audio.XXXXXX")"
cleanup() { rm -rf "$staging_dir"; }
trap cleanup EXIT
mkdir -p "$staging_dir/bin"
install -m 0755 "$recorder_executable" "$staging_dir/bin/recorder8"
install -m 0755 "$sequencer_executable" "$staging_dir/bin/sequencer8"

artifact_sha256="$(cd "$staging_dir" && {
  find bin -type f -print0 |
    LC_ALL=C sort -z |
    xargs -0 sha256sum
} | sha256sum | awk '{print $1}')"
{
  printf 'format=artemis-groovebox-audio-v1\n'
  printf 'architecture=arm64\n'
  printf 'build_mode=%s\n' "$artifact_build_mode"
  printf 'required_glibc_version=%s\n' "$required_glibc_version"
  printf 'groovebox_commit=%s\n' "$groovebox_commit"
  printf 'recorder8_commit=%s\n' "$ARTEMIS_LOCK_RECORDER8_COMMIT"
  printf 'sequencer8_commit=%s\n' "$ARTEMIS_LOCK_SEQUENCER8_COMMIT"
  printf 'juce_commit=%s\n' "$juce_commit"
  audio_manifest "$staging_dir" "$BUILD_ROOT/recorder8"
  printf 'artifact_sha256=%s\n' "$artifact_sha256"
} > "$staging_dir/manifest.env"

rm -rf "$OUTPUT_DIR"
mv "$staging_dir" "$OUTPUT_DIR"
trap - EXIT
printf '[artemis-build] staged Groovebox audio artifacts: %s\n' "$OUTPUT_DIR"
