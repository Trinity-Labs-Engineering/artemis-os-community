#!/usr/bin/env bash
set -euo pipefail

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

usage() {
  cat <<'EOF'
Usage: ./main.sh auto -b [--sd-production] [--use-prebuilt-plugins] | -c | -s

  -b  Build the Artemis image (scripts/build.sh)
      --sd-production
          Use the hardened SD profile, retaining USB mass-storage transfer.
      --use-prebuilt-plugins
          Reuse the ARM64 JUCE binaries already staged by ./main.sh plugin instead of
          recompiling tuner, meter, recorder, sequencer and Spectrum.
  -c  Copy the local bundle into Updates/ on ARTEMIS_USB_MOUNT (mounted).
      Or set ARTEMIS_USB_DEVICE to mount and unmount a device with sudo.
  -s  Download the bundle from ARTEMIS_BUILD_HOSTNAME via SSH.
      Set ARTEMIS_BUILD_REPO_DIR to the remote checkout path. Optional
      ARTEMIS_BUILD_USER and ARTEMIS_BUILD_IDENTITY_FILE override SSH config.
  -h  Show this help

Diagnostic environment:
  ARTEMIS_BUILD_MODE=verity-smoke
      Build and verify a small signed verity bundle through the -b entrypoint
      without assembling a complete image.
  ARTEMIS_SMOKE_BUNDLE_OUTPUT=PATH
      Override the diagnostic bundle output path.
EOF
}

if [[ $# -lt 1 ]]; then
  usage >&2
  exit 2
fi

case "$1" in
  -b)
    exec "$SCRIPTS_DIR/build.sh" "${@:2}"
    ;;
  -c)
    [[ $# -eq 1 ]] || { usage >&2; exit 2; }
    exec "$SCRIPTS_DIR/utilities/copy.sh"
    ;;
  -s)
    [[ $# -eq 1 ]] || { usage >&2; exit 2; }
    exec "$SCRIPTS_DIR/utilities/scp.sh"
    ;;
  -h|--help)
    [[ $# -eq 1 ]] || { usage >&2; exit 2; }
    usage
    ;;
  *)
    printf 'Unknown option: %s\n\n' "$1" >&2
    usage >&2
    exit 2
    ;;
esac
