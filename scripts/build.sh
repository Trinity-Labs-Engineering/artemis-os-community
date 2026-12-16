#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
cd "$REPO_ROOT"

usage() {
  cat <<'EOF'
Usage: scripts/build.sh [--sd-production] [--use-prebuilt-plugins]

  --sd-production       Build the hardened SD profile with USB transfer enabled
  --use-prebuilt-plugins Reuse staged ARM64 plugin binaries
  -h, --help            Show this help
EOF
}

USE_PREBUILT_PLUGINS=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --sd-production) export ARTEMIS_BUILD_PROFILE=sd-production ;;
    --use-prebuilt-plugins) USE_PREBUILT_PLUGINS=1 ;;
    -h|--help) usage; exit 0 ;;
    *) printf '[artemis-build] error: unknown build option: %s\n' "$1" >&2; exit 2 ;;
  esac
  shift
done

BUILD_MODE="${ARTEMIS_BUILD_MODE:-full}"
case "$BUILD_MODE" in
  full)
    ;;
  verity-smoke)
    exec "$REPO_ROOT/build/scripts/build_verity_smoke_bundle.sh" \
      "${ARTEMIS_SMOKE_BUNDLE_OUTPUT:-$REPO_ROOT/build/output/artemis-verity-smoke.raucb}"
    ;;
  *)
    printf '[artemis-build] error: unsupported ARTEMIS_BUILD_MODE: %s\n' "$BUILD_MODE" >&2
    exit 2
    ;;
esac

if [ "$(id -u)" -eq 0 ]; then
  printf '[artemis-build] error: do not run scripts/build.sh with sudo or as root; run ./main.sh auto -b as your normal user (it invokes sudo for image assembly)\n' >&2
  exit 1
fi

# The storage profile is also passed explicitly across sudo's environment boundary.
PROFILE_ARGS=(--profile "${ARTEMIS_BUILD_PROFILE:-default}" --writable-root --usb-transfer-size 4G)
# shellcheck source=scripts/lib/build-profile.sh
. "$SCRIPT_DIR/lib/build-profile.sh"
OUTPUT_IMAGE="build/output/$ARTEMIS_ARTIFACT_STEM.img"
# Storage hardening is independent of signing/provisioning. Development keys
# remain the default until release credentials are explicitly supplied.
RELEASE_CHANNEL="${ARTEMIS_RELEASE_CHANNEL:-development}"
case "${ARTEMIS_BUILD_PROFILE:-default}" in
  default) ;;
  sd-production)
    PROFILE_ARGS=(--profile sd-production --usb-transfer-size 4G)
    ;;
  *) printf 'Unknown ARTEMIS_BUILD_PROFILE: %s\n' "$ARTEMIS_BUILD_PROFILE" >&2; exit 2 ;;
esac

growth="${ARTEMIS_USB_GROWTH_PERCENT-75}"
if ! [[ "$growth" =~ ^0*([0-9]{1,2}|100)$ ]]; then
  printf 'ARTEMIS_USB_GROWTH_PERCENT must be an integer from 0 to 100\n' >&2
  exit 2
fi

SOURCE_LOCK="$REPO_ROOT/build/config/source-lock.env"
# shellcheck source=build/config/source-lock.env
. "$SOURCE_LOCK"

"$REPO_ROOT/build/scripts/ensure_juce.sh" \
  "$REPO_ROOT" "$ARTEMIS_LOCK_JUCE_COMMIT"
"$REPO_ROOT/build/scripts/ensure_cpp_httplib.sh" "$REPO_ROOT"
"$REPO_ROOT/build/scripts/verify_source_lock.sh" "$REPO_ROOT" "$SOURCE_LOCK"
"$REPO_ROOT/build/scripts/report_groovebox_payload_size.sh" "$REPO_ROOT"

if [ ! -f "$REPO_ROOT/$ARTEMIS_LOCK_BASE_IMAGE" ]; then
  printf 'Missing locked base image: %s\n' "$REPO_ROOT/$ARTEMIS_LOCK_BASE_IMAGE" >&2
  exit 1
fi

SURGE_PACKAGE="build/cache/surge/artemis-surge-xt_${ARTEMIS_LOCK_SURGE_VERSION}+artemis${ARTEMIS_LOCK_SURGE_PACKAGE_REVISION}.g${ARTEMIS_LOCK_SURGE_COMMIT:0:12}.${ARTEMIS_LOCK_SURGE_BUILD_PROFILE}_arm64.deb"
if [ -f "$REPO_ROOT/$SURGE_PACKAGE" ] && [ -f "$REPO_ROOT/$SURGE_PACKAGE.sha256" ]; then
  SURGE_BUILD_ARGS=(--surge-package "$SURGE_PACKAGE")
  printf '[artemis-build] reusing locked Surge XT package: %s\n' "$SURGE_PACKAGE"
else
  SURGE_BUILD_ARGS=(--build-surge-from-source)
  printf '[artemis-build] locked Surge XT package cache is empty; building it in the target rootfs\n'
fi

GROOVEBOX_AUDIO_ARTIFACTS="$REPO_ROOT/build/work/groovebox-audio/artifacts/arm64"
PLUGIN_BUILD_ARGS=()
if [ "$USE_PREBUILT_PLUGINS" = 1 ]; then
  PLUGIN_BUILD_ARGS+=(--use-prebuilt-plugins)
  printf '[artemis-build] reusing checkout ARM64 binaries for all plugin.sh JUCE targets\n'
fi
"$REPO_ROOT/build/scripts/build_groovebox_audio.sh" \
  arm64 "$GROOVEBOX_AUDIO_ARTIFACTS" "${PLUGIN_BUILD_ARGS[@]}"

JUCE_SERVICE_ARTIFACTS="$REPO_ROOT/build/work/juce-services/artifacts/arm64"
"$REPO_ROOT/build/scripts/build_juce_services.sh" \
  arm64 "$JUCE_SERVICE_ARTIFACTS" "${PLUGIN_BUILD_ARGS[@]}"

sudo --preserve-env=ARTEMIS_IMAGE_PASSWORD env \
  ARTEMIS_USB_GROWTH_PERCENT="$growth" \
  ARTEMIS_USB_TRANSFER_RESERVE_BYTES="${ARTEMIS_USB_TRANSFER_RESERVE_BYTES:-536870912}" \
  TONE3000_PUBLISHABLE_KEY="${TONE3000_PUBLISHABLE_KEY:-}" \
  ARTEMIS_BUILD_ID="${ARTEMIS_BUILD_ID:-}" \
  ARTEMIS_GUITARIX_COMMIT="$ARTEMIS_LOCK_GUITARIX_COMMIT" \
  ARTEMIS_GUITARIX_VERSION="$ARTEMIS_LOCK_GUITARIX_VERSION" \
  ARTEMIS_GUITARIX_PACKAGE_REVISION="$ARTEMIS_LOCK_GUITARIX_PACKAGE_REVISION" \
  ARTEMIS_GUITARIX_OPTIMIZATION="$ARTEMIS_LOCK_GUITARIX_OPTIMIZATION" \
  ARTEMIS_GUITARIX_TARGET_CPU="$ARTEMIS_LOCK_GUITARIX_TARGET_CPU" \
  ARTEMIS_GUITARIX_BUILD_PROFILE="$ARTEMIS_LOCK_GUITARIX_BUILD_PROFILE" \
  ARTEMIS_GUITARIX_SOURCE_INTEGRATION="$ARTEMIS_LOCK_GUITARIX_SOURCE_INTEGRATION" \
  ARTEMIS_GUITARIX_BUILD_JOBS="${ARTEMIS_GUITARIX_BUILD_JOBS:-8}" \
  ARTEMIS_SURGE_COMMIT="$ARTEMIS_LOCK_SURGE_COMMIT" \
  ARTEMIS_SURGE_VERSION="$ARTEMIS_LOCK_SURGE_VERSION" \
  ARTEMIS_SURGE_PACKAGE_REVISION="$ARTEMIS_LOCK_SURGE_PACKAGE_REVISION" \
  ARTEMIS_SURGE_BUILD_PROFILE="$ARTEMIS_LOCK_SURGE_BUILD_PROFILE" \
  ARTEMIS_SURGE_BUILD_JOBS="${ARTEMIS_SURGE_BUILD_JOBS:-8}" \
  ARTEMIS_LABWC_BUILD_JOBS="${ARTEMIS_LABWC_BUILD_JOBS:-8}" \
  ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB=600 \
  ARTEMIS_SURGE_OPTIONAL=0 \
  ARTEMIS_GROOVEBOX_AUDIO_ARTIFACTS="$GROOVEBOX_AUDIO_ARTIFACTS" \
  ARTEMIS_JUCE_SERVICE_ARTIFACTS="$JUCE_SERVICE_ARTIFACTS" \
  ARTEMIS_JACK_PROFILE="$ARTEMIS_LOCK_JACK_PROFILE" \
  ARTEMIS_NAM_COMPUTE_PROFILE="$ARTEMIS_LOCK_NAM_COMPUTE_PROFILE" \
  ./build/build_image.sh \
  --input "$ARTEMIS_LOCK_BASE_IMAGE" \
  --output "$OUTPUT_IMAGE" \
  --image-size 29G \
  --auto-storage \
  --data-size 8G \
  --audio-codec cs4282p \
  --clock-speed 2.4GHz \
  --ab-boot-layout \
  --rauc-bundle \
  --rauc-bundle-output "build/output/$ARTEMIS_BUNDLE_NAME" \
  --rauc-keyring "${ARTEMIS_RAUC_KEYRING:-build/keyring/rauc-dev.cert.pem}" \
  --rauc-cert "${ARTEMIS_RAUC_CERT:-build/keyring/rauc-dev.cert.pem}" \
  --rauc-key "${ARTEMIS_RAUC_KEY:-$HOME/.config/artemis/signing/rauc-dev.key.pem}" \
  --rt-kernel \
  --user dev \
  --hostname artemis0x0001 \
  "${PROFILE_ARGS[@]}" \
  "${SURGE_BUILD_ARGS[@]}" \
  --release-channel "$RELEASE_CHANNEL" \
  --build-guitarix-from-source \
