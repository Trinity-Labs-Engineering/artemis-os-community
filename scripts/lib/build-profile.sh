# Shared artifact names for build, USB-copy and build-server download entrypoints.
case "${ARTEMIS_BUILD_PROFILE:-default}" in
  default)
    ARTEMIS_ARTIFACT_STEM=artemis-a76-guitarix-rt-kernel-standard
    bundle_profile=standard
    ;;
  sd-production)
    ARTEMIS_ARTIFACT_STEM=artemis-cm5-lite-sd-production
    bundle_profile=sd
    ;;
  *) printf 'Unknown ARTEMIS_BUILD_PROFILE: %s\n' "$ARTEMIS_BUILD_PROFILE" >&2; exit 2 ;;
esac
if [[ -z "${ARTEMIS_BUNDLE_NAME:-}" ]]; then
  notes_file="$(dirname "${BASH_SOURCE[0]}")/../../RELEASE_NOTES.md"
  release_version="$(awk '$1 == "Artemis-OS" { print $2; exit }' "$notes_file")"
  if ! [[ "$release_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    printf 'Expected an Artemis-OS release number in %s\n' "$notes_file" >&2
    exit 2
  fi
  ARTEMIS_BUNDLE_NAME="artemis_os_${bundle_profile}_V${release_version}.raucb"
fi
case "$ARTEMIS_BUNDLE_NAME" in
  */*|.|..) printf 'ARTEMIS_BUNDLE_NAME must be a filename\n' >&2; exit 2 ;;
esac
