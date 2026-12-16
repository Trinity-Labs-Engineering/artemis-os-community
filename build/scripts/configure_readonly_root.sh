#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: configure_readonly_root.sh ROOT_DIR

Applies late image tweaks that make read-only-root production images possible:
resolver state goes to /run, rootfs swap is disabled, and operator shell state
is data-backed. Set ARTEMIS_READONLY_ROOT=1 to also boot / read-only.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
CHROOT="$SCRIPT_DIR/chroot_exec.sh"
BOOT_DIR="${ARTEMIS_IMAGE_BOOT_DIR:-$ROOT_DIR/boot/firmware}"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_HOME="/home/$IMAGE_USER"
ARTEMIS_DATA_ROOT="${ARTEMIS_DATA_ROOT:-/data/artemis}"
READONLY_ROOT="${ARTEMIS_READONLY_ROOT:-0}"
DATA_ENABLED=0

validate_user_name "$IMAGE_USER"
validate_abs_path "$ARTEMIS_DATA_ROOT"
case "$READONLY_ROOT" in
  0|1) ;;
  *) die "ARTEMIS_READONLY_ROOT must be 0 or 1" ;;
esac
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

if command -v mountpoint >/dev/null 2>&1 && mountpoint -q "$ROOT_DIR/data"; then
  DATA_ENABLED=1
fi
if [ "$DATA_ENABLED" != "1" ] && [ "${ARTEMIS_REQUIRE_DATA_PARTITION:-0}" = "1" ]; then
  die "data partition is required, but $ROOT_DIR/data is not mounted"
fi
if [ "$READONLY_ROOT" = "1" ] && [ "$DATA_ENABLED" != "1" ]; then
  die "read-only root requires a mounted /data partition"
fi

configure_resolver() {
  mkdir -p "$ROOT_DIR/etc/NetworkManager/conf.d"
  cat > "$ROOT_DIR/etc/NetworkManager/conf.d/90-artemis-readonly-resolv.conf" <<'EOF'
[main]
rc-manager=symlink
EOF
  rm -f "$ROOT_DIR/etc/resolv.conf"
  ln -s /run/NetworkManager/resolv.conf "$ROOT_DIR/etc/resolv.conf"
}

disable_rootfs_swap() {
  local swap_config="$ROOT_DIR/etc/dphys-swapfile"
  local tmp

  rm -f "$ROOT_DIR/var/swap"
  mkdir -p "$ROOT_DIR/etc/systemd/system"
  ln -sfn /dev/null "$ROOT_DIR/etc/systemd/system/dphys-swapfile.service"
  rm -f \
    "$ROOT_DIR/etc/systemd/system/multi-user.target.wants/dphys-swapfile.service" \
    "$ROOT_DIR/etc/systemd/system/swap.target.wants/dphys-swapfile.service"

  if [ -f "$swap_config" ]; then
    tmp="$(mktemp "$swap_config.XXXXXX")"
    awk '
      BEGIN { wrote = 0 }
      /^CONF_SWAPSIZE=/ {
        if (!wrote) {
          print "CONF_SWAPSIZE=0"
          wrote = 1
        }
        next
      }
      { print }
      END {
        if (!wrote) {
          print "CONF_SWAPSIZE=0"
        }
      }
    ' "$swap_config" > "$tmp"
    mv "$tmp" "$swap_config"
    chown root:root "$swap_config"
    chmod 0644 "$swap_config"
  fi
}

configure_operator_state() {
  local shell_state="$ROOT_DIR$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER"

  [ "$DATA_ENABLED" = "1" ] || return 0

  mkdir -p "$shell_state"
  touch "$shell_state/bash_history" "$shell_state/lesshst" "$shell_state/sudo_as_admin_successful"
  rm -f \
    "$ROOT_DIR$IMAGE_HOME/.bash_history" \
    "$ROOT_DIR$IMAGE_HOME/.lesshst" \
    "$ROOT_DIR$IMAGE_HOME/.sudo_as_admin_successful"
  ln -s "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/bash_history" \
    "$ROOT_DIR$IMAGE_HOME/.bash_history"
  ln -s "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/lesshst" \
    "$ROOT_DIR$IMAGE_HOME/.lesshst"
  ln -s "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER/sudo_as_admin_successful" \
    "$ROOT_DIR$IMAGE_HOME/.sudo_as_admin_successful"

  "$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "$ARTEMIS_DATA_ROOT/state/shell/$IMAGE_USER"
  "$CHROOT" "$ROOT_DIR" chown -h "$IMAGE_USER:$IMAGE_USER" \
    "$IMAGE_HOME/.bash_history" \
    "$IMAGE_HOME/.lesshst" \
    "$IMAGE_HOME/.sudo_as_admin_successful"
}

disable_sudo_lecture_marker() {
  mkdir -p "$ROOT_DIR/etc/sudoers.d"
  cat > "$ROOT_DIR/etc/sudoers.d/010-artemis-no-lecture" <<'EOF'
Defaults lecture=never
EOF
  chown root:root "$ROOT_DIR/etc/sudoers.d/010-artemis-no-lecture"
  chmod 0440 "$ROOT_DIR/etc/sudoers.d/010-artemis-no-lecture"
}

set_cmdline_root_mode() {
  local mode="$1"
  local cmdline_file
  local cmdline

  [ -f "$BOOT_DIR/cmdline.txt" ] || die "cmdline.txt not found: $BOOT_DIR/cmdline.txt"

  for cmdline_file in "$BOOT_DIR"/cmdline.txt "$BOOT_DIR"/cmdline.rootfs.*.txt; do
    [ -f "$cmdline_file" ] || continue
    cmdline="$(tr '\n' ' ' < "$cmdline_file")"
    cmdline=" $cmdline "
    cmdline="${cmdline// resize / }"
    cmdline="${cmdline// ro / }"
    cmdline="${cmdline// rw / }"
    cmdline="$(printf '%s %s\n' "$(printf '%s' "$cmdline" | xargs)" "$mode" | xargs)"
    printf '%s\n' "$cmdline" > "$cmdline_file"
  done
}

set_fstab_root_mode() {
  local mode="$1"
  local fstab="$ROOT_DIR/etc/fstab"
  local tmp status

  [ -f "$fstab" ] || die "fstab not found: $fstab"

  tmp="$(mktemp "$fstab.XXXXXX")"
  set +e
  awk -v mode="$mode" '
    function rewrite_options(options,   new_options, parts, count, i, option) {
      new_options = mode
      count = split(options, parts, ",")
      for (i = 1; i <= count; i++) {
        option = parts[i]
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", option)
        if (option == "" || option == "defaults" || option == "ro" || option == "rw") {
          continue
        }
        new_options = new_options "," option
      }
      return new_options
    }

    /^[[:space:]]*#/ || NF < 4 {
      print
      next
    }

    $2 == "/" {
      $4 = rewrite_options($4)
      changed = 1
      printf "%s\t%s\t%s\t%s\t%s\t%s\n", $1, $2, $3, $4, ($5 == "" ? "0" : $5), ($6 == "" ? "1" : $6)
      next
    }

    { print }

    END {
      if (!changed) {
        exit 42
      }
    }
  ' "$fstab" > "$tmp"
  status="$?"
  set -e
  if [ "$status" -ne 0 ]; then
    rm -f "$tmp"
    if [ "$status" -eq 42 ]; then
      die "could not find root filesystem entry in $fstab"
    fi
    return "$status"
  fi
  mv "$tmp" "$fstab"
  chown root:root "$fstab"
  chmod 0644 "$fstab"
}

write_readonly_tmpfs_mounts() {
  local fstab="$ROOT_DIR/etc/fstab"
  local tmp

  mkdir -p "$ROOT_DIR/tmp" "$ROOT_DIR/var/tmp"
  chmod 1777 "$ROOT_DIR/tmp" "$ROOT_DIR/var/tmp"

  tmp="$(mktemp "$fstab.XXXXXX")"
  awk '
    /^# BEGIN ARTEMIS READONLY ROOT$/ { skip = 1; next }
    /^# END ARTEMIS READONLY ROOT$/ { skip = 0; next }
    !skip { print }
  ' "$fstab" > "$tmp"
  mv "$tmp" "$fstab"

  cat >> "$fstab" <<'EOF'
# BEGIN ARTEMIS READONLY ROOT
tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777 0 0
tmpfs /var/tmp tmpfs rw,nosuid,nodev,mode=1777 0 0
/data/system/systemd-linger /var/lib/systemd/linger none bind,x-systemd.requires-mounts-for=/data,x-systemd.requires=artemis-readonly-state.service 0 0
# END ARTEMIS READONLY ROOT
EOF
  chown root:root "$fstab"
  chmod 0644 "$fstab"
}

remove_readonly_tmpfs_mounts() {
  local fstab="$ROOT_DIR/etc/fstab"
  local tmp

  tmp="$(mktemp "$fstab.XXXXXX")"
  awk '
    /^# BEGIN ARTEMIS READONLY ROOT$/ { skip = 1; next }
    /^# END ARTEMIS READONLY ROOT$/ { skip = 0; next }
    !skip { print }
  ' "$fstab" > "$tmp"
  mv "$tmp" "$fstab"
  chown root:root "$fstab"
  chmod 0644 "$fstab"
}

configure_readonly_services() {
  local payload_root unit
  payload_root="$(repo_root_from_script)/build/rootfs"
  # StateDirectory=systemd/linger is created before logind executes. Its mount
  # target must exist in the image, and its source must also be created at boot:
  # RAUC replaces rootfs/bootfs but deliberately preserves the existing /data.
  install -d -m 0755 "$ROOT_DIR/var/lib/systemd/linger" \
    "$ROOT_DIR/usr/local/sbin" "$ROOT_DIR/etc/systemd/system" \
    "$ROOT_DIR/etc/systemd/system/systemd-logind.service.d"
  install -m 0755 "$payload_root/usr/local/sbin/artemis_prepare_readonly_state" \
    "$ROOT_DIR/usr/local/sbin/artemis_prepare_readonly_state"
  install -m 0644 "$payload_root/etc/systemd/system/artemis-readonly-state.service" \
    "$ROOT_DIR/etc/systemd/system/artemis-readonly-state.service"
  cat > "$ROOT_DIR/etc/systemd/system/systemd-logind.service.d/90-artemis-readonly-state.conf" <<'EOF'
[Unit]
RequiresMountsFor=/var/lib/systemd/linger
EOF
  # Layout and SSH enablement are completed by the image builder. These vendor
  # first-boot helpers try to resize /, disable units in /etc, or remove a FAT
  # SSH marker, all of which conflict with the read-only image policy.
  for unit in rpi-resize.service systemd-growfs-root.service sshswitch.service; do
    ln -sfn /dev/null "$ROOT_DIR/etc/systemd/system/$unit"
  done
}

enable_readonly_root() {
  log "enabling production read-only rootfs"
  set_cmdline_root_mode ro
  set_fstab_root_mode ro
  write_readonly_tmpfs_mounts
  configure_readonly_services
}

enable_writable_root() {
  log "ensuring development writable rootfs"
  set_cmdline_root_mode rw
  set_fstab_root_mode rw
  remove_readonly_tmpfs_mounts
}

# Package postinst scripts can generate a per-build D-Bus ID. systemd
# consults it on first boot, so never imprint it on every copy of a slot.
# Keep the mount point available for transient IDs on read-only systems.
rm -f -- "$ROOT_DIR/etc/machine-id"
printf 'uninitialized\n' > "$ROOT_DIR/etc/machine-id"
chmod 0444 "$ROOT_DIR/etc/machine-id"
mkdir -p "$ROOT_DIR/var/lib/dbus"
ln -sfnT /etc/machine-id "$ROOT_DIR/var/lib/dbus/machine-id"

log "configuring read-only-root readiness support"
configure_resolver
disable_rootfs_swap
configure_operator_state
disable_sudo_lecture_marker
if [ "$READONLY_ROOT" = "1" ]; then
  enable_readonly_root
else
  enable_writable_root
fi
log "configured read-only-root support"
