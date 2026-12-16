#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: build_rauc_bundle.sh IMAGE BUNDLE_OUTPUT

Builds and verifies a signed RAUC verity bundle from IMAGE.

Optional:
  ARTEMIS_RAUC_KEYRING=PATH            Public keyring used to verify the bundle
  ARTEMIS_RAUC_CERT=PATH               Signing certificate, default: keyring
  ARTEMIS_RAUC_KEY=PATH                Signing private key
  ARTEMIS_RAUC_INTERMEDIATE=PATH       Optional intermediate certificate
  ARTEMIS_RAUC_COMPATIBLE=NAME         RAUC compatible, default: artemis-cm5
  ARTEMIS_RAUC_BUNDLE_VERSION=VERSION  Bundle version, default: output basename
  ARTEMIS_RAUC_MKSQUASHFS_ARGS=ARGS    Optional mksquashfs arguments
  ARTEMIS_AB_BOOT_LAYOUT=1             Bundle bootfs.vfat and rootfs.ext4
                                       from boot/root slot A
USAGE
}

absolute_path() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$(pwd -P)" "$1" ;;
  esac
}

validate_manifest_value() {
  local name="$1"
  local value="$2"

  case "$value" in
    ''|*[$'\n\r']*|*"'"*)
      die "invalid $name value"
      ;;
  esac
}

validate_public_cert() {
  local path="$1"
  local label="$2"

  [ -f "$path" ] || die "$label not found: $path"
  if grep -q "PRIVATE KEY" "$path"; then
    die "$label must be a public certificate, not a private key: $path"
  fi
  grep -q "BEGIN CERTIFICATE" "$path" ||
    die "$label does not look like a PEM certificate: $path"
}

validate_private_key() {
  local path="$1"

  [ -f "$path" ] || die "RAUC signing key not found: $path"
  grep -q "PRIVATE KEY" "$path" ||
    die "RAUC signing key does not look like a PEM private key: $path"
}

expect_shell_value() {
  local file="$1"
  local key="$2"
  local value="$3"

  if ! grep -qxF "$key='$value'" "$file"; then
    die "verified bundle metadata mismatch for $key"
  fi
}

expect_shell_number() {
  local file="$1"
  local key="$2"
  local value="$3"

  if ! grep -qxF -e "$key=$value" -e "$key='$value'" "$file"; then
    die "verified bundle metadata mismatch for $key"
  fi
}

find_shell_image_index() {
  local file="$1"
  local name="$2"

  awk -F= -v expected="$name" '
    $1 ~ /^RAUC_IMAGE_NAME_[0-9]+$/ && $0 == $1 "='\''" expected "'\''" {
      sub(/^RAUC_IMAGE_NAME_/, "", $1)
      print $1
      exit
    }
  ' "$file"
}

expect_shell_image() {
  local file="$1"
  local name="$2"
  local class="$3"
  local digest="$4"
  local size="$5"
  local index

  index="$(find_shell_image_index "$file" "$name")"
  [ -n "$index" ] || die "verified bundle metadata missing image $name"
  expect_shell_value "$file" "RAUC_IMAGE_NAME_$index" "$name"
  expect_shell_value "$file" "RAUC_IMAGE_CLASS_$index" "$class"
  expect_shell_value "$file" "RAUC_IMAGE_DIGEST_$index" "$digest"
  expect_shell_number "$file" "RAUC_IMAGE_SIZE_$index" "$size"
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 2 ] || { usage >&2; exit 2; }

require_linux
require_root
require_cmd blockdev
require_cmd dd
require_cmd e2fsck
require_cmd losetup
require_cmd mksquashfs
require_cmd rauc
require_cmd sha256sum
require_cmd stat

IMAGE="$(absolute_path "$1")"
BUNDLE_OUTPUT="$(absolute_path "$2")"
RAUC_KEYRING="$(absolute_path "${ARTEMIS_RAUC_KEYRING:-$(repo_root_from_script)/build/keyring/rauc-dev.cert.pem}")"
RAUC_CERT="${ARTEMIS_RAUC_CERT:-$RAUC_KEYRING}"
RAUC_CERT="$(absolute_path "$RAUC_CERT")"
RAUC_KEY="$(absolute_path "${ARTEMIS_RAUC_KEY:-$HOME/.config/artemis/signing/rauc-dev.key.pem}")"
RAUC_INTERMEDIATE="${ARTEMIS_RAUC_INTERMEDIATE:-}"
RAUC_COMPATIBLE="${ARTEMIS_RAUC_COMPATIBLE:-artemis-cm5}"
RAUC_BUNDLE_VERSION="${ARTEMIS_RAUC_BUNDLE_VERSION:-$(basename "${BUNDLE_OUTPUT%.raucb}")}"
RAUC_MKSQUASHFS_ARGS="${ARTEMIS_RAUC_MKSQUASHFS_ARGS:-}"
AB_BOOT_LAYOUT="${ARTEMIS_AB_BOOT_LAYOUT:-0}"
LOOP_DEV=""
WORK_DIR=""

if [ -n "$RAUC_INTERMEDIATE" ]; then
  RAUC_INTERMEDIATE="$(absolute_path "$RAUC_INTERMEDIATE")"
fi

[ -f "$IMAGE" ] || die "image not found: $IMAGE"
[ "$IMAGE" != "$BUNDLE_OUTPUT" ] || die "bundle output must differ from image path"
validate_public_cert "$RAUC_KEYRING" "RAUC keyring"
validate_public_cert "$RAUC_CERT" "RAUC signing certificate"
validate_private_key "$RAUC_KEY"
if [ -n "$RAUC_INTERMEDIATE" ]; then
  validate_public_cert "$RAUC_INTERMEDIATE" "RAUC intermediate certificate"
fi
validate_manifest_value ARTEMIS_RAUC_COMPATIBLE "$RAUC_COMPATIBLE"
validate_manifest_value ARTEMIS_RAUC_BUNDLE_VERSION "$RAUC_BUNDLE_VERSION"
case "$AB_BOOT_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_BOOT_LAYOUT must be 0 or 1" ;;
esac

cleanup() {
  set +e
  if [ -n "${LOOP_DEV:-}" ] && losetup "$LOOP_DEV" >/dev/null 2>&1; then
    losetup -d "$LOOP_DEV" >/dev/null 2>&1 || true
  fi
  if [ -n "${WORK_DIR:-}" ]; then
    rm -rf "$WORK_DIR"
  fi
}
trap cleanup EXIT

output_dir="$(dirname "$BUNDLE_OUTPUT")"
mkdir -p "$output_dir"
WORK_DIR="$(mktemp -d "$output_dir/.artemis-rauc-bundle.XXXXXX")"
CONTENT_DIR="$WORK_DIR/content"
ROOTFS_IMAGE="$CONTENT_DIR/rootfs.ext4"
BOOTFS_IMAGE="$CONTENT_DIR/bootfs.vfat"
MANIFEST="$CONTENT_DIR/manifest.raucm"
TMP_BUNDLE="$WORK_DIR/$(basename "$BUNDLE_OUTPUT").tmp"
INFO_READABLE="$WORK_DIR/bundle-info.txt"
INFO_SHELL="$WORK_DIR/bundle-info.env"
mkdir -p "$CONTENT_DIR"

log "extracting RAUC payload partition(s) from $IMAGE"
LOOP_DEV="$(losetup --find --show --partscan "$IMAGE")"
if command -v udevadm >/dev/null 2>&1; then
  udevadm settle
fi
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  wait_for_partitions "$LOOP_DEV" 2 5 || die "A/B payload partitions unavailable for $LOOP_DEV"
  BOOT_DEV="$(partition_path "$LOOP_DEV" 2)" || die "could not find bootfs-a partition for $LOOP_DEV"
  ROOT_DEV="$(partition_path "$LOOP_DEV" 5)" || die "could not find rootfs-a partition for $LOOP_DEV"
else
  BOOT_DEV=""
  wait_for_partitions "$LOOP_DEV" 2 || die "rootfs partition unavailable for $LOOP_DEV"
  ROOT_DEV="$(partition_path "$LOOP_DEV" 2)" || die "could not find rootfs partition for $LOOP_DEV"
fi

set +e
e2fsck -fy "$ROOT_DEV"
fsck_status="$?"
set -e
[ "$fsck_status" -le 1 ] || die "rootfs filesystem check failed for $ROOT_DEV"

rootfs_size="$(blockdev --getsize64 "$ROOT_DEV")"
dd if="$ROOT_DEV" of="$ROOTFS_IMAGE" bs=16M iflag=fullblock conv=sparse,fsync status=progress
sync "$ROOTFS_IMAGE"
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  bootfs_size="$(blockdev --getsize64 "$BOOT_DEV")"
  dd if="$BOOT_DEV" of="$BOOTFS_IMAGE" bs=16M iflag=fullblock conv=sparse,fsync status=progress
  sync "$BOOTFS_IMAGE"
fi
losetup -d "$LOOP_DEV"
LOOP_DEV=""

rootfs_sha256="$(sha256sum "$ROOTFS_IMAGE" | awk '{ print $1 }')"
rootfs_stat_size="$(stat -c '%s' "$ROOTFS_IMAGE")"
[ "$rootfs_stat_size" = "$rootfs_size" ] ||
  die "copied rootfs size is $rootfs_stat_size bytes, expected $rootfs_size"
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  bootfs_sha256="$(sha256sum "$BOOTFS_IMAGE" | awk '{ print $1 }')"
  bootfs_stat_size="$(stat -c '%s' "$BOOTFS_IMAGE")"
  [ "$bootfs_stat_size" = "$bootfs_size" ] ||
    die "copied bootfs size is $bootfs_stat_size bytes, expected $bootfs_size"
fi

cat > "$MANIFEST" <<EOF
[update]
compatible=$RAUC_COMPATIBLE
version=$RAUC_BUNDLE_VERSION

[bundle]
format=verity

[image.rootfs]
filename=rootfs.ext4
EOF
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  cat >> "$MANIFEST" <<EOF

[image.bootfs]
filename=bootfs.vfat

[hooks]
filename=artemis-profile-check
hooks=install-check;
EOF
  case "${ARTEMIS_BUILD_PROFILE:-default}" in
    default) echo standard ;;
    sd-production) echo sd-production ;;
    *) die "unknown bundle profile" ;;
  esac > "$CONTENT_DIR/artemis-profile"
  printf '%s\n' "$RAUC_BUNDLE_VERSION" > "$CONTENT_DIR/artemis-version"
  if [[ -n ${ARTEMIS_BUILD_ID:-} ]]; then
    printf '%s\n' "$ARTEMIS_BUILD_ID" > "$CONTENT_DIR/artemis-build-id"
  fi
  install -m755 "$SCRIPT_DIR/../rootfs/usr/lib/rauc/artemis-profile-check" "$CONTENT_DIR/"
fi

rauc_args=(
  bundle
  "--signing-keyring=$RAUC_KEYRING"
  "--cert=$RAUC_CERT"
  "--key=$RAUC_KEY"
)
if [ -n "$RAUC_INTERMEDIATE" ]; then
  rauc_args+=("--intermediate=$RAUC_INTERMEDIATE")
fi
if [ -n "$RAUC_MKSQUASHFS_ARGS" ]; then
  rauc_args+=("--mksquashfs-args=$RAUC_MKSQUASHFS_ARGS")
fi
rauc_args+=("$CONTENT_DIR" "$TMP_BUNDLE")

log "building RAUC bundle $BUNDLE_OUTPUT"
rauc "${rauc_args[@]}"

log "verifying RAUC bundle signature and manifest"
rauc "--keyring=$RAUC_KEYRING" info "$TMP_BUNDLE" > "$INFO_READABLE"
if ! grep -q "Bundle Format:.*verity" "$INFO_READABLE"; then
  die "verified bundle is not a verity bundle"
fi
rauc "--keyring=$RAUC_KEYRING" info --output-format=shell "$TMP_BUNDLE" > "$INFO_SHELL"
expect_shell_value "$INFO_SHELL" RAUC_MF_COMPATIBLE "$RAUC_COMPATIBLE"
expect_shell_value "$INFO_SHELL" RAUC_MF_VERSION "$RAUC_BUNDLE_VERSION"
expect_shell_image "$INFO_SHELL" rootfs.ext4 rootfs "$rootfs_sha256" "$rootfs_size"
if [ "$AB_BOOT_LAYOUT" = "1" ]; then
  expect_shell_image "$INFO_SHELL" bootfs.vfat bootfs "$bootfs_sha256" "$bootfs_size"
fi

mv -f "$TMP_BUNDLE" "$BUNDLE_OUTPUT"
chmod 0644 "$BUNDLE_OUTPUT"
log "built and verified RAUC bundle: $BUNDLE_OUTPUT"
