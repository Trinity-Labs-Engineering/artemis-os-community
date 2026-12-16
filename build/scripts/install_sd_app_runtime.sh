#!/usr/bin/env bash
# The signed root supplies runtimes. Only the player can opt into an app on /data.
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
source "$script_dir/lib.sh"
require_root
[[ $# == 1 && -d $1/etc && ${ARTEMIS_BUILD_PROFILE:-} == sd-production ]] ||
    die "expected a mounted SD production root"
"$script_dir/chroot_exec.sh" "$1" /bin/bash -euo pipefail -c '
    apt-get install -y --no-install-recommends --no-upgrade \
        flatpak cage libfuse2t64 openjdk-25-jre unzip curl ca-certificates \
        build-essential pkg-config libncurses-dev nano \
        libaml1 libneatvnc1 libjansson4 openssl

    # Keep the authenticated archives (including copyright files). Never install
    # the system VNC server, its PAM module or its startup units on this profile.
    stage=$(mktemp -d)
    chown _apt:root "$stage"
    cd "$stage"
    apt-get download btop wayvnc
    for name in btop wayvnc; do
        dpkg-deb -x "${name}_"*.deb "$name"
        "$name/usr/bin/$name" --version >/dev/null
        install -Dm644 "${name}_"*.deb "/usr/share/artemis/appman/$name.deb"
    done
    cd /
    rm -rf -- "$stage"
'
