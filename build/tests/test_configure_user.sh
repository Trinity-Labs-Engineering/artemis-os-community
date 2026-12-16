#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
CONFIGURE_USER="$REPO_ROOT/build/scripts/configure_user.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-configure-user-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
BOOT_DIR="$WORK_DIR/boot"
STUB_DIR="$WORK_DIR/bin"
CHROOT_LOG="$WORK_DIR/chroot.log"

mkdir -p "$ROOT_DIR" "$BOOT_DIR" "$STUB_DIR" "$ROOT_DIR/etc" "$ROOT_DIR/lib/systemd/system"
touch "$ROOT_DIR/lib/systemd/system/ssh.service"

cat > "$STUB_DIR/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod +x "$STUB_DIR/id"

cat > "$STUB_DIR/chroot" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "$CHROOT_LOG"
exit 0
EOF
chmod +x "$STUB_DIR/chroot"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_IMAGE_BOOT_DIR="$BOOT_DIR" \
  ARTEMIS_IMAGE_USER=dev \
  ARTEMIS_IMAGE_PASSWORD=devpass \
  ARTEMIS_IMAGE_HOSTNAME=artemis-test \
  "$CONFIGURE_USER" "$ROOT_DIR"

grep -q ' chpasswd$' "$CHROOT_LOG"
if grep -qxF "$ROOT_DIR chpasswd" "$CHROOT_LOG"; then
  printf 'configure_user invoked chpasswd without chroot_exec PATH setup\n' >&2
  exit 1
fi

grep -qF 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin chpasswd' "$CHROOT_LOG"
grep -qxF 'artemis-test' "$ROOT_DIR/etc/hostname"
grep -qxF $'127.0.1.1\tartemis-test' "$ROOT_DIR/etc/hosts"
grep -qxF 'PasswordAuthentication yes' "$ROOT_DIR/etc/ssh/sshd_config.d/10-artemis-phase1.conf"
if grep -Eq 'rtprio|nice[[:space:]]+-' "$ROOT_DIR/etc/security/limits.d/artemis-audio.conf"; then
  printf 'configure_user granted process-wide scheduler privileges outside supervised audio services\n' >&2
  exit 1
fi

# An image built without provisioning must also lock any pre-existing login.
: > "$CHROOT_LOG"
env -u ARTEMIS_IMAGE_PASSWORD PATH="$STUB_DIR:$PATH" ARTEMIS_IMAGE_USER=tester \
  "$CONFIGURE_USER" "$ROOT_DIR"
grep -qF 'usermod --password ! tester' "$CHROOT_LOG"
if grep -q ' chpasswd$' "$CHROOT_LOG"; then
  echo 'Unexpected password assignment on an unprovisioned image' >&2
  exit 1
fi

printf 'configure_user chroot wrapper test passed\n'
