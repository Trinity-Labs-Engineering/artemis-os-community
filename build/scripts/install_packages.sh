#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: install_packages.sh ROOT_DIR

Installs the Phase 1 Wayland kiosk package set into a mounted image.
Includes RAUC runtime tools needed by updateable rootfs images.

Optional:
  ARTEMIS_APT_FULL_UPGRADE=1       Run apt full-upgrade (disabled by default)
  ARTEMIS_AUDIO_CODEC=pcm3060|cs4282p|none
                                   Install codec-specific build dependencies;
                                   default: cs4282p
  ARTEMIS_RT_KERNEL=1              Install Raspberry Pi PREEMPT_RT kernel
  ARTEMIS_NODE_SETUP_SCRIPT=PATH   Chroot-runnable script that installs a
                                   project-approved Node.js 20.19+ or 22.12+
                                   apt source
USAGE
}

validate_kernel_release_name() {
  case "$1" in
    ''|*[!a-zA-Z0-9.+_-]*)
      die "invalid kernel release '$1'"
      ;;
  esac
}

apt_candidate_available() {
  local package="$1"
  local candidate

  candidate="$(
    "$CHROOT" "$ROOT_DIR" apt-cache policy "$package" 2>/dev/null |
      awk '$1 == "Candidate:" { print $2; exit }'
  )"
  [ -n "$candidate" ] && [ "$candidate" != "(none)" ]
}

apt_candidate_conflicts_with() {
  local package="$1"
  local conflicting_package="$2"
  local candidate

  candidate="$(
    "$CHROOT" "$ROOT_DIR" apt-cache policy "$package" 2>/dev/null |
      awk '$1 == "Candidate:" { print $2; exit }'
  )"
  [ -n "$candidate" ] && [ "$candidate" != "(none)" ] || return 1

  "$CHROOT" "$ROOT_DIR" apt-cache show "$package=$candidate" 2>/dev/null |
    awk -v conflicting_package="$conflicting_package" '
      $1 == "Conflicts:" || $1 == "Breaks:" {
        for (field = 2; field <= NF; field++) {
          gsub(/,/, "", $field)
          if ($field == conflicting_package) found = 1
        }
      }
      END { exit !found }
    '
}

select_apt_package() {
  local package

  for package in "$@"; do
    if apt_candidate_available "$package"; then
      printf '%s\n' "$package"
      return 0
    fi
  done

  return 1
}

node_version_supported() {
  local version="$1"
  local major minor

  IFS=. read -r major minor _ <<EOF_VERSION
$version
EOF_VERSION
  case "$major" in
    ''|*[!0-9]*) return 1 ;;
  esac
  case "$minor" in
    ''|*[!0-9]*) return 1 ;;
  esac

  if [ "$major" -eq 20 ]; then
    [ "$minor" -ge 19 ]
  elif [ "$major" -eq 22 ]; then
    [ "$minor" -ge 12 ]
  else
    [ "$major" -gt 22 ]
  fi
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
AUDIO_CODEC="${ARTEMIS_AUDIO_CODEC:-cs4282p}"
RT_KERNEL="${ARTEMIS_RT_KERNEL:-0}"
REQUESTED_KERNEL_RELEASE="${ARTEMIS_KERNEL_RELEASE:-}"
APT_FULL_UPGRADE="${ARTEMIS_APT_FULL_UPGRADE:-0}"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
validate_audio_codec_name "$AUDIO_CODEC"
if [ -n "$REQUESTED_KERNEL_RELEASE" ]; then
  validate_kernel_release_name "$REQUESTED_KERNEL_RELEASE"
fi
case "$RT_KERNEL" in
  0|1) ;;
  *) die "ARTEMIS_RT_KERNEL must be 0 or 1" ;;
esac
case "$APT_FULL_UPGRADE" in
  0|1) ;;
  *) die "ARTEMIS_APT_FULL_UPGRADE must be 0 or 1" ;;
esac

packages=(
  bluez
  alsa-utils
  apulse
  labwc
  wayland-utils
  wlr-randr
  dbus-user-session
  curl
  device-tree-compiler
  dmsetup
  dosfstools
  exfatprogs
  fonts-roboto
  gcc
  gir1.2-gtk-3.0
  gir1.2-gtklayershell-0.1
  gir1.2-vte-2.91
  git
  i2c-tools
  kmod
  jackd2
  jack-example-tools
  libc6-dev
  libjack-jackd2-dev
  libsndfile1-dev
  libasound2-plugins
  mc
  network-manager
  openssh-server
  rsync
  sudo
  python3
  python3-gi
  python3-pip
  python3-serial
  python3-venv
  qrencode
  raspi-utils
  nodejs
  npm
  plymouth
  rauc
  rauc-service
  squashfs-tools
  swaybg
  wtype
  xauth
  xvfb
  xwayland
  python3-tk
)

NODE_SETUP_CHROOT_PATH="/tmp/artemis-node-setup.sh"
NODE_SETUP_STAGED=0
cleanup_node_setup() {
  if [ "$NODE_SETUP_STAGED" = "1" ]; then
    rm -f "$ROOT_DIR$NODE_SETUP_CHROOT_PATH"
  fi
}
trap cleanup_node_setup EXIT

if [ -n "${ARTEMIS_NODE_SETUP_SCRIPT:-}" ]; then
  [ -f "$ARTEMIS_NODE_SETUP_SCRIPT" ] || die "Node setup script not found: $ARTEMIS_NODE_SETUP_SCRIPT"
  mkdir -p "$ROOT_DIR/tmp"
  install -m 0755 "$ARTEMIS_NODE_SETUP_SCRIPT" "$ROOT_DIR$NODE_SETUP_CHROOT_PATH"
  NODE_SETUP_STAGED=1
  log "configuring project-approved Node.js apt source"
  "$CHROOT" "$ROOT_DIR" "$NODE_SETUP_CHROOT_PATH"
  rm -f "$ROOT_DIR$NODE_SETUP_CHROOT_PATH"
  NODE_SETUP_STAGED=0
fi

log "updating apt package lists"
"$CHROOT" "$ROOT_DIR" apt-get update

if apt_candidate_conflicts_with nodejs npm; then
  filtered_packages=()
  for package in "${packages[@]}"; do
    [ "$package" = npm ] || filtered_packages+=("$package")
  done
  packages=("${filtered_packages[@]}")
  log "selected nodejs package includes npm; omitting the conflicting separate npm package"
fi

if [ "$APT_FULL_UPGRADE" = "1" ]; then
  log "running apt full-upgrade"
  "$CHROOT" "$ROOT_DIR" apt-get full-upgrade -y
fi

if [ "$RT_KERNEL" = "1" ]; then
  if [ -n "$REQUESTED_KERNEL_RELEASE" ]; then
    packages+=(
      "linux-image-$REQUESTED_KERNEL_RELEASE"
      "linux-headers-$REQUESTED_KERNEL_RELEASE"
    )
  else
    packages+=(
      linux-image-rpi-v8-rt
      linux-headers-rpi-v8-rt
    )
  fi
fi

case "$AUDIO_CODEC" in
  pcm3060|cs4282p)
    packages+=(
      build-essential
      kmod
      xz-utils
    )

    if [ "$RT_KERNEL" = "1" ] && [ -n "$REQUESTED_KERNEL_RELEASE" ]; then
      header_candidates=("linux-headers-$REQUESTED_KERNEL_RELEASE")
    elif [ "$RT_KERNEL" = "1" ]; then
      header_candidates=(linux-headers-rpi-v8-rt)
    else
      kernel_release="$(select_kernel_release "$ROOT_DIR" "${ARTEMIS_KERNEL_RELEASE:-}")"
      header_candidates=(linux-headers-rpi-2712 "linux-headers-$kernel_release")
    fi

    header_package="$(select_apt_package "${header_candidates[@]}" || true)"
    [ -n "$header_package" ] ||
      die "no installable kernel headers found (tried: ${header_candidates[*]})"
    packages+=("$header_package")
    ;;
esac

chromium_package="$(select_apt_package chromium chromium-browser || true)"
[ -n "$chromium_package" ] || die "neither chromium nor chromium-browser has an apt candidate"
packages+=("$chromium_package")

deduplicated_packages=()
seen_packages="|"
for package in "${packages[@]}"; do
  case "$seen_packages" in
    *"|$package|"*) ;;
    *)
      deduplicated_packages+=("$package")
      seen_packages="${seen_packages}${package}|"
      ;;
  esac
done
packages=("${deduplicated_packages[@]}")

log "installing Phase 1 package set"
"$CHROOT" "$ROOT_DIR" apt-get install --no-install-recommends -y "${packages[@]}"

node_version="$("$CHROOT" "$ROOT_DIR" node -p 'process.versions.node' 2>/dev/null || true)"
if ! node_version_supported "$node_version"; then
  die "Node.js 20.19+ or 22.12+ is required; found ${node_version:-unavailable}; provide ARTEMIS_NODE_SETUP_SCRIPT for this base image"
fi

if ! "$CHROOT" "$ROOT_DIR" /bin/sh -eu -c '
for command_name do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    printf "%s is required but unavailable\n" "$command_name" >&2
    exit 1
  fi
done
' sh amixer aplay arecord apulse jack_connect jack_disconnect jack_lsp jack_bufsize npm xvfb-run; then
  die "required audio commands are unavailable; ensure the audio package set is available for this base image"
fi

trap - EXIT
log "installed packages with Node.js version $node_version"
