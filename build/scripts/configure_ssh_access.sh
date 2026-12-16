#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
. "$SCRIPT_DIR/lib.sh"
require_root
ROOT_DIR="$1"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
validate_user_name "$IMAGE_USER"
[ "$IMAGE_USER" != root ] && [ "$IMAGE_USER" != artemis-mod ] || die 'SSH settings require the existing application account'
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
"$CHROOT" "$ROOT_DIR" id "$IMAGE_USER" >/dev/null
install -D -m 0755 "$REPO_ROOT/build/rootfs/usr/local/sbin/artemis-ssh-access" "$ROOT_DIR/usr/local/sbin/artemis-ssh-access"
install -Dm755 "$REPO_ROOT/build/rootfs/usr/local/sbin/artemis-ssh-identity" "$ROOT_DIR/usr/local/sbin/artemis-ssh-identity"
mkdir -p "$ROOT_DIR/etc/cloud/cloud.cfg.d" "$ROOT_DIR/etc/systemd/system"
printf 'ssh_deletekeys: false\nssh_genkeytypes: []\n' > "$ROOT_DIR/etc/cloud/cloud.cfg.d/99-artemis-ssh.cfg"
for unit in regenerate_ssh_host_keys.service sshd-keygen.service; do
  ln -sfn /dev/null "$ROOT_DIR/etc/systemd/system/$unit"
done
mkdir -p "$ROOT_DIR/etc/artemis"
printf '%s\n' "$IMAGE_USER" > "$ROOT_DIR/etc/artemis/ssh-account"
chmod 0644 "$ROOT_DIR/etc/artemis/ssh-account"
# Use the existing account and its home/groups. Do not create artemis-mod or
# change its successor's development password before local SSH setup is used.
python3 - "$ROOT_DIR/etc/pam.d" "$IMAGE_USER" <<'PY_PAM'
import pathlib, sys
pam = pathlib.Path(sys.argv[1])
user = sys.argv[2]
sshd = pam / 'sshd'
text = sshd.read_text()
legacy = ('# Artemis SSH password authentication\n'
          'auth [success=1 default=ignore] pam_succeed_if.so user != artemis-mod\n'
          'auth [success=done default=die] pam_exec.so quiet expose_authtok /usr/local/sbin/artemis-ssh-access authenticate\n')
sshd.write_text(text.replace(legacy, ''))
common = pam / 'common-auth'
text = common.read_text()
include = '@include artemis-account-auth\n'
if include not in text:
    common.write_text(include + text)
# Skip this entire path for other users. Before setup, use the normal system
# password. After setup, a wrong password must never fall back to that password.
(pam / 'artemis-account-auth').write_text(
    f'auth [success=2 default=ignore] pam_succeed_if.so user != {user}\n'
    'auth [success=ignore default=1] pam_exec.so quiet seteuid /usr/local/sbin/artemis-ssh-access password-configured\n'
    'auth [success=done default=die] pam_exec.so quiet seteuid expose_authtok /usr/local/sbin/artemis-ssh-access authenticate\n')
PY_PAM
mkdir -p "$ROOT_DIR/etc/ssh/sshd_config.d" "$ROOT_DIR/etc/sudoers.d" "$ROOT_DIR/etc/systemd/system/ssh.service.d" "$ROOT_DIR/etc/systemd/system/ssh.socket.d"
# First-value SSH settings are read before the development defaults.
printf 'Include /data/system/ssh-access/sshd.conf\n' > "$ROOT_DIR/etc/ssh/sshd_config.d/00-artemis-access.conf"
cat > "$ROOT_DIR/etc/systemd/system/artemis-ssh-access-prepare.service" <<'UNIT'
[Unit]
Description=Prepare persistent Artemis SSH identity and account settings
DefaultDependencies=no
After=local-fs.target
Conflicts=shutdown.target
Before=shutdown.target
RequiresMountsFor=/data
Before=ssh.service ssh.socket

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/artemis-ssh-identity
ExecStart=/usr/local/sbin/artemis-ssh-access prepare
RemainAfterExit=yes
UNIT
for unit in ssh.service ssh.socket; do
  cat > "$ROOT_DIR/etc/systemd/system/$unit.d/artemis-access.conf" <<'UNIT'
[Unit]
RequiresMountsFor=/data
Requires=artemis-ssh-access-prepare.service
After=artemis-ssh-access-prepare.service
ConditionPathExists=!/data/system/ssh-access/disabled
UNIT
done
cat > "$ROOT_DIR/etc/sudoers.d/021-artemis-ssh-access" <<SUDO
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-ssh-access status
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-ssh-access setup-password
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-ssh-access reset
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-ssh-access disable
$IMAGE_USER ALL=(root) NOPASSWD: /usr/local/sbin/artemis-ssh-access enable
SUDO
chmod 0440 "$ROOT_DIR/etc/sudoers.d/021-artemis-ssh-access"
