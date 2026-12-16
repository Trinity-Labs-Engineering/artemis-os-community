#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(cd "$SCRIPT_DIR/../.." && pwd -P)}"
ARCH="${1:-arm64}"
OUTPUT_DIR="${2:-$REPO_ROOT/build/work/juce-services/artifacts/$ARCH}"
ARTIFACT_SOURCE="${3:-build}"

die() {
  printf '[artemis-build] JUCE service build failed: %s\n' "$*" >&2
  exit 1
}

case "$ARCH" in arm64|aarch64) ;; *) die "image artifacts must target arm64 (got $ARCH)" ;; esac
case "$ARTIFACT_SOURCE" in
  build|--use-prebuilt-plugins) ;;
  *) die "unsupported artifact source: $ARTIFACT_SOURCE" ;;
esac
[ "$(uname -s)" = Linux ] || die "ARM64 service artifacts require a Linux host"

case "$(uname -m)" in
  aarch64|arm64) BUILD_MODE=native-arm64 ;;
  x86_64|amd64) BUILD_MODE=cross-arm64 ;;
  *) die "unsupported build host architecture: $(uname -m)" ;;
esac

for command_name in file readelf sha256sum; do
  command -v "$command_name" >/dev/null 2>&1 || die "required command not found: $command_name"
done
if [ "$ARTIFACT_SOURCE" = build ]; then
  for command_name in cmake ninja; do
    command -v "$command_name" >/dev/null 2>&1 || die "required command not found: $command_name"
  done
  if [ "$BUILD_MODE" = cross-arm64 ]; then
    command -v aarch64-linux-gnu-g++ >/dev/null 2>&1 || die "aarch64-linux-gnu-g++ is required for the ARM64 cross-build"
  fi
fi

JUCE_SOURCE_DIR="${JUCE_SOURCE_DIR:-$REPO_ROOT/src/juce}"
. "$SCRIPT_DIR/audio_manifest.sh"
. "$REPO_ROOT/build/config/source-lock.env"
[ "$(realpath "$JUCE_SOURCE_DIR")" = "$(realpath "$REPO_ROOT/src/juce")" ] || die "use the pinned src/juce checkout"
"$SCRIPT_DIR/ensure_juce.sh" "$REPO_ROOT" "$ARTEMIS_LOCK_JUCE_COMMIT"
HTTPLIB_SOURCE_DIR="${HTTPLIB_DIR:-$REPO_ROOT/src/cpp-httplib}"
SYSROOT="${ARTEMIS_ARM64_SYSROOT:-${ARM_SYSROOT:-${PI_SYSROOT:-/opt/pi-sysroot}}}"
[ -f "$JUCE_SOURCE_DIR/CMakeLists.txt" ] || die "JUCE source is missing at $JUCE_SOURCE_DIR"
[ -f "$HTTPLIB_SOURCE_DIR/httplib.h" ] || die "cpp-httplib source is missing at $HTTPLIB_SOURCE_DIR"
if [ "$ARTIFACT_SOURCE" = build ] && [ "$BUILD_MODE" = cross-arm64 ]; then
  [ -d "$SYSROOT/usr/include" ] || die "ARM64 sysroot not found at $SYSROOT"
fi

BUILD_ROOT="${ARTEMIS_JUCE_SERVICES_BUILD_DIR:-$REPO_ROOT/build/work/juce-services/$BUILD_MODE}"
case "$(realpath -m -- "$BUILD_ROOT")" in "$REPO_ROOT/build/work/juce-services/"*) ;; *) die "build directory must be below build/work/juce-services" ;; esac

build_service() {
  name="$1"
  source_dir="$2"
  target="$3"
  toolchain="$4"
  build_dir="$BUILD_ROOT/$name"
  args=(
    -S "$source_dir" -B "$build_dir" -G Ninja
    -DCMAKE_BUILD_TYPE=Release
    -DJUCE_ENABLE_MODULE_SOURCE_GROUPS=OFF
  )
  case "$name" in
    spectrum|compressor) args+=("-DJUCE_SOURCE_DIR=$JUCE_SOURCE_DIR") ;;
    *) args+=("-DJUCE_DIR=$JUCE_SOURCE_DIR" "-DHTTPLIB_DIR=$HTTPLIB_SOURCE_DIR") ;;
  esac
  if [ "$BUILD_MODE" = cross-arm64 ]; then
    args+=("-DCMAKE_TOOLCHAIN_FILE=$toolchain" "-DPI_SYSROOT=$SYSROOT" "-DARM_SYSROOT=$SYSROOT")
  fi
  cmake "${args[@]}"
  cmake --build "$build_dir" --parallel "${JOBS:-8}" --target "$target"
}

if [ "$ARTIFACT_SOURCE" = --use-prebuilt-plugins ]; then
  tuner="${ARTEMIS_PREBUILT_TUNER:-$REPO_ROOT/src/houston/plugins/tuner/bin/houston_tuner_service}"
  spectrum="${ARTEMIS_PREBUILT_SPECTRUM:-$REPO_ROOT/src/waveforms/spectrum/bin/Artemis Spectrum}"
  compressor="${ARTEMIS_PREBUILT_COMPRESSOR:-$REPO_ROOT/src/waveforms/compressor/bin/Artemis Compressor}"
  meter="${ARTEMIS_PREBUILT_METER:-$REPO_ROOT/src/houston/plugins/meter/bin/houston_meter_service}"
  artifact_build_mode=prebuilt-checkout
  printf '[artemis-build] staging prebuilt tuner, Spectrum, Compressor and meter ARM64 services\n'
else
  # By default start clean. For consecutive profiles CMake can reuse the same
  # object tree, while still configuring, building and verifying each target.
  if [ "${ARTEMIS_INCREMENTAL_AUDIO:-0}" != 1 ]; then rm -rf "$BUILD_ROOT"; fi
  mkdir -p "$BUILD_ROOT"
  build_service tuner "$REPO_ROOT/src/houston/plugins/yin-tuner" HoustonTunerService \
    "$REPO_ROOT/src/houston/plugins/yin-tuner/cmake/aarch64-toolchain.cmake"
  build_service spectrum "$REPO_ROOT/src/waveforms/spectrum" spectrum_Standalone \
    "$REPO_ROOT/src/waveforms/spectrum/cmake/linux-aarch64.cmake"
  build_service compressor "$REPO_ROOT/src/waveforms/compressor" compressor_meter_Standalone \
    "$REPO_ROOT/src/waveforms/compressor/cmake/linux-aarch64.cmake"
  compressor="$BUILD_ROOT/compressor/compressor_meter_artefacts/Release/Standalone/Artemis Compressor"
  build_service meter "$REPO_ROOT/src/houston/plugins/meter" HoustonMeterService \
    "$REPO_ROOT/src/houston/plugins/meter/cmake/aarch64-toolchain.cmake"
  tuner="$BUILD_ROOT/tuner/bin/houston_tuner_service"
  spectrum="$BUILD_ROOT/spectrum/spectrum_artefacts/Release/Standalone/Artemis Spectrum"
  meter="$BUILD_ROOT/meter/bin/houston_meter_service"
  artifact_build_mode="$BUILD_MODE"
fi
verified_executables=("$tuner" "$spectrum" "$meter" "$compressor")
for executable in "${verified_executables[@]}"; do
  [ -x "$executable" ] || die "expected executable was not built: $executable"
  if LC_ALL=C grep -aqE 'JUCE v8[.]|juce_version_8_' "$executable"; then
    die "JUCE 8 binary rejected. Rebuild the plugin against the locked JUCE checkout."
  fi
  file "$executable" | grep -Eq 'ARM aarch64|ARM64' || die "expected an ARM64 executable: $executable"
done

required_glibc_version="$(for executable in "${verified_executables[@]}"; do readelf --version-info "$executable"; done |
  grep -oE 'GLIBC_[0-9]+(\.[0-9]+)+' | sed 's/GLIBC_//' | sort -V | tail -n1)"
TARGET_GLIBC_VERSION="${ARTEMIS_JUCE_SERVICES_TARGET_GLIBC_VERSION:-2.41}"
[ -n "$required_glibc_version" ] || die "could not determine the services' required glibc version"
[ "$(printf '%s\n%s\n' "$required_glibc_version" "$TARGET_GLIBC_VERSION" | sort -V | tail -n1)" = "$TARGET_GLIBC_VERSION" ] ||
  die "services require glibc $required_glibc_version, but the locked image provides $TARGET_GLIBC_VERSION"

output_parent="$(dirname "$OUTPUT_DIR")"
mkdir -p "$output_parent"
OUTPUT_DIR="$(realpath -m -- "$OUTPUT_DIR")"
case "$OUTPUT_DIR" in "$REPO_ROOT/build/work/juce-services/artifacts/"*|"$REPO_ROOT/build/cache/juce-services/"*) ;; *) die "artifact output is outside an allowed directory" ;; esac
staging_dir="$(mktemp -d "$output_parent/.juce-services.XXXXXX")"
trap 'rm -rf "$staging_dir"' EXIT
mkdir -p "$staging_dir/bin"
install -m 0755 "$tuner" "$staging_dir/bin/houston_tuner_service"
install -m 0755 "$spectrum" "$staging_dir/bin/artemis-spectrum"
install -m 0755 "$compressor" "$staging_dir/bin/artemis-compressor"
install -m 0755 "$meter" "$staging_dir/bin/houston_meter_service"
artifact_sha256="$(cd "$staging_dir" && find bin -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}')"
{
  printf 'format=artemis-juce-services-v1\narchitecture=arm64\nbuild_mode=%s\n' "$artifact_build_mode"
  if [ "$ARTIFACT_SOURCE" = --use-prebuilt-plugins ]; then
    printf 'verified_prebuilt_targets=tuner,meter,recorder,sequencer,spectrum,compressor\n'
  fi
  audio_manifest "$staging_dir" "$BUILD_ROOT/tuner"
  if [ "$ARTIFACT_SOURCE" = build ]; then
    printf 'juce_commit=%s\n' "$ARTEMIS_LOCK_JUCE_COMMIT"
    for component in waveforms houston/plugins/meter houston/plugins/yin-tuner; do
      key="${component##*/}"
      printf '%s_commit=%s\n' "${key//-/_}" "$(git -C "$REPO_ROOT/src/$component" rev-parse HEAD)"
    done
  fi
  printf 'required_glibc_version=%s\nartifact_sha256=%s\n' "$required_glibc_version" "$artifact_sha256"
} > "$staging_dir/manifest.env"
rm -rf "$OUTPUT_DIR"
mv "$staging_dir" "$OUTPUT_DIR"
trap - EXIT
printf '[artemis-build] staged tuner, Spectrum, Compressor and meter ARM64 artifacts: %s\n' "$OUTPUT_DIR"
