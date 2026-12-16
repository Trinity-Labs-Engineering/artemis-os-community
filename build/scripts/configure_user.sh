#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_user.sh ROOT_DIR

Creates/configures the bring-up user, hostname, SSH password auth, and required
hardware access groups.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
CHROOT="$SCRIPT_DIR/chroot_exec.sh"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_PASSWORD="${ARTEMIS_IMAGE_PASSWORD:-}"
IMAGE_HOSTNAME="${ARTEMIS_IMAGE_HOSTNAME:-artemis}"
IMAGE_HOME="/home/$IMAGE_USER"
BOOT_DIR="${ARTEMIS_IMAGE_BOOT_DIR:-$ROOT_DIR/boot/firmware}"

validate_user_name "$IMAGE_USER"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

log "configuring user $IMAGE_USER"
"$CHROOT" "$ROOT_DIR" /bin/bash -lc '
set -euo pipefail
for group_name in sudo audio dialout gpio i2c video input render; do
  getent group "$group_name" >/dev/null || groupadd "$group_name"
done
'

if "$CHROOT" "$ROOT_DIR" id "$IMAGE_USER" >/dev/null 2>&1; then
  "$CHROOT" "$ROOT_DIR" usermod -d "$IMAGE_HOME" -s /bin/bash "$IMAGE_USER"
else
  "$CHROOT" "$ROOT_DIR" useradd -m -d "$IMAGE_HOME" -s /bin/bash "$IMAGE_USER"
fi

"$CHROOT" "$ROOT_DIR" usermod -aG sudo,audio,dialout,gpio,i2c,video,input,render "$IMAGE_USER"
if [[ -n "$IMAGE_PASSWORD" ]]; then
  printf '%s:%s\n' "$IMAGE_USER" "$IMAGE_PASSWORD" | "$CHROOT" "$ROOT_DIR" chpasswd
else
  "$CHROOT" "$ROOT_DIR" usermod --password '!' "$IMAGE_USER"
fi

mkdir -p "$ROOT_DIR/etc/security/limits.d"
cat > "$ROOT_DIR/etc/security/limits.d/artemis-audio.conf" <<EOF
@audio       -  memlock    unlimited
$IMAGE_USER  -  memlock    unlimited
EOF

printf '%s\n' "$IMAGE_HOSTNAME" > "$ROOT_DIR/etc/hostname"
if [ -f "$ROOT_DIR/etc/hosts" ]; then
  if grep -qE '^127\.0\.1\.1[[:space:]]+' "$ROOT_DIR/etc/hosts"; then
    sed -i "s/^127\\.0\\.1\\.1.*/127.0.1.1\t$IMAGE_HOSTNAME/" "$ROOT_DIR/etc/hosts"
  else
    printf '127.0.1.1\t%s\n' "$IMAGE_HOSTNAME" >> "$ROOT_DIR/etc/hosts"
  fi
else
  {
    printf '127.0.0.1\tlocalhost\n'
    printf '127.0.1.1\t%s\n' "$IMAGE_HOSTNAME"
  } > "$ROOT_DIR/etc/hosts"
fi

mkdir -p "$ROOT_DIR/etc/ssh/sshd_config.d"
cat > "$ROOT_DIR/etc/ssh/sshd_config.d/10-artemis-phase1.conf" <<'SSHD'
PasswordAuthentication yes
PermitRootLogin no
SSHD

if [ -f "$ROOT_DIR/lib/systemd/system/ssh.service" ]; then
  mkdir -p "$ROOT_DIR/etc/systemd/system/multi-user.target.wants"
  ln -sfn /lib/systemd/system/ssh.service "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/ssh.service"
fi

mkdir -p "$ROOT_DIR/etc/systemd/system"
find "$ROOT_DIR/etc/systemd/system" -path '*/userconfig.service' -type l -delete
ln -sfn /dev/null "$ROOT_DIR/etc/systemd/system/userconfig.service"
if [ -d "$BOOT_DIR" ]; then
  rm -f "$BOOT_DIR/failed_userconf" "$BOOT_DIR/failed_userconf.txt"
fi
rm -f "$ROOT_DIR/boot/failed_userconf" "$ROOT_DIR/boot/failed_userconf.txt"

log "configured hostname, SSH, and user groups"
