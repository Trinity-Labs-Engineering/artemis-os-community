#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/scripts/lib.sh"

usage() {
  cat <<'USAGE'
Usage: sudo build/build_image.sh --input pi-os-lite.img --output artemis-phase1.img [options]

Options:
  --profile NAME            default or sd-production (CM5 Lite, hardened SD)
  --input PATH              Source Raspberry Pi OS Lite 64-bit image
  --output PATH             Output image to create/overwrite
  --image-size SIZE         Expand output image before mounting, default: 10G
  --auto-storage            Size data and USB on first flash (full A/B, pinned kernel)
  --data-size SIZE          Size reserved for the /data partition, default: 4G
  --usb-transfer-size SIZE  Preallocated exFAT user-transfer image, default: 2G
  --no-usb-transfer         Do not create or enable the USB transfer volume
  --no-resize               Do not expand the output image
  --no-data-partition       Keep the old boot+rootfs-only layout
  --ab-layout               Create boot, rootfs-a, rootfs-b, and data partitions
  --ab-boot-layout          Create selector, boot-a, boot-b, rootfs-a,
                            rootfs-b, and data partitions; implies --ab-layout
  --single-rootfs           Keep the single-rootfs layout, default
  --read-only-root          Boot production images with / mounted read-only
  --writable-root           Boot with the normal writable rootfs, default
  --user NAME               Image login/application user, default: lite
  --password PASSWORD       Set the image login password (default: password login locked)
  --hostname NAME           Hostname, default: artemis
  --clock-speed SPEED       CPU clock speed (for example 2.4GHz), default: 2.4GHz
  --wayland-transform DEG   wlr-randr transform, default: 270
  --audio-codec CODEC       Hardware audio codec profile, default: cs4282p
                            Use "none" to skip codec overlay/module install
  --no-audio-codec          Alias for --audio-codec none
  --jack-profile PROFILE    Boot-time JACK frames/periods profile, default: 32/2
                            Supported: 32/2, 64/2, 128/2, 128/3, 256/2
  --audio-irq-pattern REGEX Target-verified /proc/interrupts action matcher
                            used only for read-only audio IRQ auditing
  --rt-kernel               Install and boot the Raspberry Pi PREEMPT_RT kernel
  --no-rt-kernel            Use the normal Raspberry Pi kernel, default
  --kernel-release RELEASE  Kernel release for out-of-tree modules,
                            default: newest rpi-2712 release, or rpi-v8-rt
                            when --rt-kernel is enabled
  --display-type TYPE       Display type (A or B), default: B
  --pcm3060-codec-ref REF   raspberrypi/linux ref for PCM3060 codec modules,
                            default: auto from the selected kernel release
  --cs4282p-codec-ref REF   torvalds/linux ref for CS4282P CS530x codec
                            modules, default: pinned mainline commit
  --node-setup-script PATH  Chroot-runnable script that installs a project
                            approved Node.js package source
  --app-build MODE          UI build mode: auto, host, or chroot; default: auto
  --build-cache-dir PATH    Persistent host cache for apt, npm, app assets, and
                            Guitarix packages; default: build/cache
  --no-build-cache          Disable the persistent host build cache
  --guitarix-package PATH   Use this prebuilt Artemis Guitarix Debian package
  --build-guitarix-from-source
                            Explicitly build and cache Guitarix when no valid
                            package is available (slow, one-time operation)
  --surge-package PATH      Use this prebuilt Artemis Surge XT ARM64 package
  --build-surge-from-source Build/cache the standalone Surge XT .deb in the
                            ARM64 image chroot, then install it if <= size cap
  --rauc-keyring PATH       Public RAUC keyring certificate to install,
                            default: build/keyring/rauc-dev.cert.pem
  --rauc-bundle             Build a signed RAUC bundle, default for --ab-layout
  --no-rauc-bundle          Skip bundle creation for this image
  --rauc-bundle-output PATH RAUC bundle path, default: OUTPUT with .raucb suffix
  --rauc-bundle-version VER RAUC bundle version, default: bundle basename
  --rauc-cert PATH          RAUC signing certificate, default: --rauc-keyring
  --rauc-key PATH           RAUC signing private key,
                            default: $HOME/.config/artemis/signing/rauc-dev.key.pem
  --rauc-intermediate PATH  Optional RAUC intermediate signing certificate
  --release-manifest-output PATH
                            Release JSON path, default: bundle stem.release.json
  --release-channel NAME    Manifest channel, default: development
  --release-bundle-url URL  Published bundle URL, default: bundle filename
  --release-notes-url URL   Optional public release-notes URL
  --release-notes PATH      Release announcement embedded in the image, default:
                            RELEASE_NOTES.md
  --no-release-manifest     Do not generate release JSON with the RAUC bundle
  --skip-app-init           Copy apps but do not run Launchpad/Houston init
  --no-kiosk                Install kiosk files but do not enable the service
  --full-upgrade            Run apt full-upgrade (opt-in for refreshed releases)
  --no-full-upgrade         Skip apt full-upgrade, the default
  -h, --help                Show this help
USAGE
}

copy_output_image() {
  local input="$1"
  local output="$2"

  mkdir -p "$(dirname "$output")"
  if [ "$input" = "$output" ]; then
    die "input and output image paths must be different"
  fi

  log "copying base image to $output"
  cp --reflink=auto --sparse=always "$input" "$output"
}

size_to_bytes() {
  local size="$1"

  numfmt --from=iec "$size" 2>/dev/null ||
    numfmt --from=si "$size" 2>/dev/null
}

create_ab_boot_layout() {
  local image="$1"
  local size="$2"
  local data_size="$3"
  local loop_dev="" work_dir="" rootfs_image boot_seed
  local boot_mount="" selector_mount="" boot_a_mount="" boot_b_mount=""
  local old_boot_dev old_root_dev selector_dev boot_a_dev boot_b_dev root_a_dev root_b_dev data_dev
  local data_bytes image_bytes logical_sector_size image_sectors data_sectors data_start_sector
  local alignment_sectors alignment_remainder current_boot_start_sector current_boot_end_sector
  local current_boot_size_sectors current_root_start_sector current_root_end_sector current_root_size_sectors
  local boot_a_start_sector boot_a_end_sector boot_b_start_sector boot_b_end_sector
  local extended_start_sector usable_root_area_sectors root_slot_sectors
  local root_a_start_sector root_a_end_sector root_b_start_sector root_b_end_sector
  local logical_gap_sectors rootfs_size fsck_status

  [ -n "$size" ] || die "--ab-boot-layout cannot be used with --no-resize"
  [ -n "$data_size" ] || die "--ab-boot-layout requires the /data partition"
  require_cmd parted
  require_cmd e2fsck
  require_cmd e2label
  require_cmd resize2fs
  require_cmd losetup
  require_cmd mkfs.ext4
  require_cmd mkfs.vfat
  require_cmd numfmt
  require_cmd blockdev
  require_cmd dd
  require_cmd rsync

  log "expanding output image to $size"
  truncate -s "$size" "$image"
  loop_dev="$(losetup --find --show --partscan "$image")"
  cleanup_ab_boot_loop() {
    set +e
    for mount_path in "$boot_b_mount" "$boot_a_mount" "$selector_mount" "$boot_mount"; do
      [ -n "${mount_path:-}" ] && mountpoint -q "$mount_path" && umount "$mount_path" >/dev/null 2>&1
    done
    [ -n "${loop_dev:-}" ] && losetup "$loop_dev" >/dev/null 2>&1 && losetup -d "$loop_dev" >/dev/null 2>&1
    [ -n "${work_dir:-}" ] && rm -rf "$work_dir"
  }
  resize_die() {
    cleanup_ab_boot_loop
    die "$@"
  }
  trap cleanup_ab_boot_loop RETURN ERR

  if command -v udevadm >/dev/null 2>&1; then
    udevadm settle
  fi
  wait_for_partitions "$loop_dev" 1 2 || resize_die "source partitions unavailable for $loop_dev"
  old_boot_dev="$(partition_path "$loop_dev" 1)" || resize_die "could not find boot partition for $loop_dev"
  old_root_dev="$(partition_path "$loop_dev" 2)" || resize_die "could not find root partition for $loop_dev"

  work_dir="$(mktemp -d "$(dirname "$image")/.artemis-ab-boot.XXXXXX")"
  rootfs_image="$work_dir/rootfs-a.ext4"
  boot_seed="$work_dir/boot-seed"
  boot_mount="$work_dir/boot-source"
  selector_mount="$work_dir/selector"
  boot_a_mount="$work_dir/boot-a"
  boot_b_mount="$work_dir/boot-b"
  mkdir -p "$boot_seed" "$boot_mount" "$selector_mount" "$boot_a_mount" "$boot_b_mount"

  log "saving source boot and root filesystems before repartitioning"
  mount "$old_boot_dev" "$boot_mount"
  rsync -a "$boot_mount"/ "$boot_seed"/
  umount "$boot_mount"

  set +e
  e2fsck -fy "$old_root_dev"
  fsck_status="$?"
  set -e
  [ "$fsck_status" -le 1 ] || resize_die "rootfs filesystem check failed for $old_root_dev"
  rootfs_size="$(blockdev --getsize64 "$old_root_dev")"
  dd if="$old_root_dev" of="$rootfs_image" bs=16M iflag=fullblock conv=sparse,fsync status=progress
  sync "$rootfs_image"

  data_bytes="$(size_to_bytes "$data_size")" ||
    resize_die "invalid --data-size value: $data_size"
  image_bytes="$(blockdev --getsize64 "$loop_dev")"
  logical_sector_size="$(blockdev --getss "$loop_dev")"
  [ "$data_bytes" -gt 0 ] || resize_die "--data-size must be greater than zero"
  [ "$data_bytes" -lt "$image_bytes" ] ||
    resize_die "--data-size $data_size is larger than output image size $size"

  image_sectors=$((image_bytes / logical_sector_size))
  data_sectors=$(((data_bytes + logical_sector_size - 1) / logical_sector_size))
  data_start_sector=$((image_sectors - data_sectors))
  alignment_sectors=$((1048576 / logical_sector_size))
  [ "$alignment_sectors" -gt 0 ] || alignment_sectors=1
  alignment_remainder=$((data_start_sector % alignment_sectors))
  if [ "$alignment_remainder" -ne 0 ]; then
    data_start_sector=$((data_start_sector - alignment_remainder))
  fi

  current_boot_start_sector="$(partition_start_sector "$loop_dev" 1)"
  current_boot_end_sector="$(partition_end_sector "$loop_dev" 1)"
  current_root_start_sector="$(partition_start_sector "$loop_dev" 2)"
  current_root_end_sector="$(partition_end_sector "$loop_dev" 2)"
  [ -n "$current_boot_start_sector" ] || resize_die "could not inspect boot partition start for $loop_dev"
  [ -n "$current_boot_end_sector" ] || resize_die "could not inspect boot partition end for $loop_dev"
  [ -n "$current_root_start_sector" ] || resize_die "could not inspect root partition start for $loop_dev"
  [ -n "$current_root_end_sector" ] || resize_die "could not inspect root partition end for $loop_dev"
  current_boot_size_sectors=$((current_boot_end_sector - current_boot_start_sector + 1))
  current_root_size_sectors=$((current_root_end_sector - current_root_start_sector + 1))

  boot_a_start_sector=$((current_boot_end_sector + 1))
  alignment_remainder=$((boot_a_start_sector % alignment_sectors))
  if [ "$alignment_remainder" -ne 0 ]; then
    boot_a_start_sector=$((boot_a_start_sector + alignment_sectors - alignment_remainder))
  fi
  boot_a_end_sector=$((boot_a_start_sector + current_boot_size_sectors - 1))
  boot_b_start_sector=$((boot_a_end_sector + 1))
  alignment_remainder=$((boot_b_start_sector % alignment_sectors))
  if [ "$alignment_remainder" -ne 0 ]; then
    boot_b_start_sector=$((boot_b_start_sector + alignment_sectors - alignment_remainder))
  fi
  boot_b_end_sector=$((boot_b_start_sector + current_boot_size_sectors - 1))
  extended_start_sector=$((boot_b_end_sector + 1))
  alignment_remainder=$((extended_start_sector % alignment_sectors))
  if [ "$alignment_remainder" -ne 0 ]; then
    extended_start_sector=$((extended_start_sector + alignment_sectors - alignment_remainder))
  fi

  logical_gap_sectors="$alignment_sectors"
  usable_root_area_sectors=$((data_start_sector - extended_start_sector - (3 * logical_gap_sectors)))
  [ "$usable_root_area_sectors" -gt 0 ] ||
    resize_die "--image-size $size leaves no room for A/B rootfs slots"
  root_slot_sectors=$((usable_root_area_sectors / 2))
  alignment_remainder=$((root_slot_sectors % alignment_sectors))
  if [ "$alignment_remainder" -ne 0 ]; then
    root_slot_sectors=$((root_slot_sectors - alignment_remainder))
  fi
  [ "$root_slot_sectors" -gt 0 ] ||
    resize_die "--image-size $size leaves no room for A/B rootfs slots"
  [ "$current_root_size_sectors" -le "$root_slot_sectors" ] ||
    resize_die "cannot create full A/B boot layout without shrinking the input rootfs; choose a larger --image-size or smaller --data-size"

  root_a_start_sector=$((extended_start_sector + logical_gap_sectors))
  root_a_end_sector=$((root_a_start_sector + root_slot_sectors - 1))
  root_b_start_sector=$((root_a_end_sector + 1 + logical_gap_sectors))
  root_b_end_sector=$((root_b_start_sector + root_slot_sectors - 1))
  [ "$root_b_end_sector" -lt "$data_start_sector" ] ||
    resize_die "--image-size $size leaves no gap between rootfs-b and /data"

  log "creating full A/B boot partition layout"
  parted -s "$loop_dev" -- rm 2
  parted -s -a none "$loop_dev" -- mkpart primary fat32 "${boot_a_start_sector}s" "${boot_a_end_sector}s"
  parted -s -a none "$loop_dev" -- mkpart primary fat32 "${boot_b_start_sector}s" "${boot_b_end_sector}s"
  parted -s -a none "$loop_dev" -- mkpart extended "${extended_start_sector}s" 100%
  parted -s -a none "$loop_dev" -- mkpart logical ext4 "${root_a_start_sector}s" "${root_a_end_sector}s"
  parted -s -a none "$loop_dev" -- mkpart logical ext4 "${root_b_start_sector}s" "${root_b_end_sector}s"
  parted -s -a none "$loop_dev" -- mkpart logical ext4 "${data_start_sector}s" 100%
  if command -v partprobe >/dev/null 2>&1; then
    partprobe "$loop_dev" || true
  fi
  if command -v udevadm >/dev/null 2>&1; then
    udevadm settle
  fi

  wait_for_partitions "$loop_dev" 1 2 3 5 6 7 || resize_die "A/B boot partitions unavailable for $loop_dev"
  selector_dev="$(partition_path "$loop_dev" 1)" || resize_die "could not find selector partition for $loop_dev"
  boot_a_dev="$(partition_path "$loop_dev" 2)" || resize_die "could not find bootfs-a partition for $loop_dev"
  boot_b_dev="$(partition_path "$loop_dev" 3)" || resize_die "could not find bootfs-b partition for $loop_dev"
  root_a_dev="$(partition_path "$loop_dev" 5)" || resize_die "could not find rootfs-a partition for $loop_dev"
  root_b_dev="$(partition_path "$loop_dev" 6)" || resize_die "could not find rootfs-b partition for $loop_dev"
  data_dev="$(partition_path "$loop_dev" 7)" || resize_die "could not find data partition for $loop_dev"

  mkfs.vfat -F 32 -n ARTBOOTSEL "$selector_dev" >/dev/null
  mkfs.vfat -F 32 -n ARTBOOT-A "$boot_a_dev" >/dev/null
  mkfs.vfat -F 32 -n ARTBOOT-B "$boot_b_dev" >/dev/null
  mkfs.ext4 -F -L ARTEMIS-ROOT-B "$root_b_dev" >/dev/null
  mkfs.ext4 -F -L ARTEMIS-DATA "$data_dev" >/dev/null

  log "restoring bootfs-a and bootfs-b seed contents"
  mount "$selector_dev" "$selector_mount"
  mount "$boot_a_dev" "$boot_a_mount"
  mount "$boot_b_dev" "$boot_b_mount"
  cat > "$selector_mount/autoboot.txt" <<'EOF'
[all]
tryboot_a_b=1
boot_partition=2
[tryboot]
boot_partition=3
EOF
  : > "$selector_mount/config.txt"
  rsync -a "$boot_seed"/ "$boot_a_mount"/
  rsync -a "$boot_seed"/ "$boot_b_mount"/
  sync "$selector_mount" "$boot_a_mount" "$boot_b_mount"
  umount "$boot_b_mount"
  umount "$boot_a_mount"
  umount "$selector_mount"

  log "restoring rootfs-a"
  dd if="$rootfs_image" of="$root_a_dev" bs=16M iflag=fullblock conv=fsync status=progress
  sync "$root_a_dev"
  set +e
  e2fsck -fy "$root_a_dev"
  fsck_status="$?"
  set -e
  [ "$fsck_status" -le 1 ] || resize_die "restored rootfs-a filesystem check failed for $root_a_dev"
  resize2fs "$root_a_dev"
  e2label "$root_a_dev" ARTEMIS-ROOT-A

  losetup -d "$loop_dev"
  loop_dev=""
  rm -rf "$work_dir"
  work_dir=""
  trap - RETURN ERR
}

resize_output_image() {
  local image="$1"
  local size="$2"
  local data_size="$3"
  local ab_layout="$4"
  local ab_boot_layout="$5"
  local loop_dev root_dev root_b_dev data_dev root_end
  local data_bytes image_bytes current_root_end_sector current_root_start_sector
  local current_root_size_sectors logical_sector_size
  local image_sectors data_sectors data_start_sector root_end_sector
  local alignment_sectors alignment_remainder root_area_sectors root_slot_sectors
  local root_b_start_sector root_b_end_sector

  [ -n "$size" ] || return 0
  require_cmd parted
  require_cmd e2fsck
  require_cmd resize2fs
  require_cmd losetup
  require_cmd mkfs.ext4
  require_cmd numfmt
  require_cmd blockdev

  if [ "$ab_boot_layout" = "1" ]; then
    create_ab_boot_layout "$image" "$size" "$data_size"
    return 0
  fi

  log "expanding output image to $size"
  truncate -s "$size" "$image"
  loop_dev="$(losetup --find --show --partscan "$image")"
  cleanup_resize_loop() {
    losetup -d "$loop_dev" >/dev/null 2>&1 || true
  }
  resize_die() {
    cleanup_resize_loop
    die "$@"
  }
  trap cleanup_resize_loop RETURN ERR

  wait_for_partitions "$loop_dev" 1 2 || resize_die "source partitions unavailable for $loop_dev"
  root_end="100%"
  if [ -n "$data_size" ]; then
    if [ "$ab_layout" = "1" ]; then
      if partition_path "$loop_dev" 3 >/dev/null 2>&1 ||
         partition_path "$loop_dev" 4 >/dev/null 2>&1; then
        resize_die "A/B layout requested, but partition 3 or 4 already exists in $image"
      fi
    elif partition_path "$loop_dev" 3 >/dev/null 2>&1; then
      resize_die "data partition requested, but partition 3 already exists in $image"
    fi

    data_bytes="$(size_to_bytes "$data_size")" ||
      resize_die "invalid --data-size value: $data_size"
    image_bytes="$(blockdev --getsize64 "$loop_dev")"
    logical_sector_size="$(blockdev --getss "$loop_dev")"
    [ "$data_bytes" -gt 0 ] || resize_die "--data-size must be greater than zero"
    [ "$data_bytes" -lt "$image_bytes" ] ||
      resize_die "--data-size $data_size is larger than output image size $size"

    image_sectors=$((image_bytes / logical_sector_size))
    data_sectors=$(((data_bytes + logical_sector_size - 1) / logical_sector_size))
    data_start_sector=$((image_sectors - data_sectors))
    alignment_sectors=$((1048576 / logical_sector_size))
    [ "$alignment_sectors" -gt 0 ] || alignment_sectors=1
    alignment_remainder=$((data_start_sector % alignment_sectors))
    if [ "$alignment_remainder" -ne 0 ]; then
      data_start_sector=$((data_start_sector - alignment_remainder))
    fi

    current_root_start_sector="$(partition_start_sector "$loop_dev" 2)"
    current_root_end_sector="$(partition_end_sector "$loop_dev" 2)"
    [ -n "$current_root_start_sector" ] || resize_die "could not inspect root partition start for $loop_dev"
    [ -n "$current_root_end_sector" ] || resize_die "could not inspect root partition end for $loop_dev"
    current_root_size_sectors=$((current_root_end_sector - current_root_start_sector + 1))

    if [ "$ab_layout" = "1" ]; then
      root_area_sectors=$((data_start_sector - current_root_start_sector))
      root_slot_sectors=$((root_area_sectors / 2))
      alignment_remainder=$((root_slot_sectors % alignment_sectors))
      if [ "$alignment_remainder" -ne 0 ]; then
        root_slot_sectors=$((root_slot_sectors - alignment_remainder))
      fi
      [ "$root_slot_sectors" -gt 0 ] ||
        resize_die "--image-size $size leaves no room for A/B rootfs slots"
      [ "$current_root_size_sectors" -le "$root_slot_sectors" ] ||
        resize_die "cannot create A/B layout without shrinking the input rootfs; choose a larger --image-size or smaller --data-size"
      root_end_sector=$((current_root_start_sector + root_slot_sectors - 1))
      root_b_start_sector=$((root_end_sector + 1))
      root_b_end_sector=$((root_b_start_sector + root_slot_sectors - 1))
      [ "$root_b_end_sector" -lt "$data_start_sector" ] ||
        resize_die "--image-size $size leaves no gap between rootfs-b and /data"
    else
      root_end_sector=$((data_start_sector - 1))
      [ "$root_end_sector" -gt 0 ] ||
        resize_die "--data-size $data_size leaves no space for rootfs"
      if [ "$current_root_end_sector" -gt "$root_end_sector" ]; then
        resize_die "cannot reserve $data_size for /data without shrinking the input rootfs; choose a larger --image-size or smaller --data-size"
      fi
    fi
    root_end="${root_end_sector}s"
  fi

  parted -s "$loop_dev" -- resizepart 2 "$root_end"
  if command -v partprobe >/dev/null 2>&1; then
    partprobe "$loop_dev" || true
  fi
  if command -v udevadm >/dev/null 2>&1; then
    udevadm settle
  fi
  wait_for_partitions "$loop_dev" 2 || resize_die "root partition unavailable for $loop_dev"
  root_dev="$(partition_path "$loop_dev" 2)" || resize_die "could not find root partition for $loop_dev"
  e2fsck -fy "$root_dev" || {
    status="$?"
    [ "$status" -le 1 ] || return "$status"
  }
  resize2fs "$root_dev"

  if [ -n "$data_size" ] && [ "$ab_layout" = "1" ]; then
    log "creating inactive rootfs-b partition"
    parted -s -a none "$loop_dev" -- mkpart primary ext4 "${root_b_start_sector}s" "${root_b_end_sector}s"
    log "creating /data partition of $data_size"
    parted -s -a none "$loop_dev" -- mkpart primary ext4 "${data_start_sector}s" 100%
    if command -v partprobe >/dev/null 2>&1; then
      partprobe "$loop_dev" || true
    fi
    if command -v udevadm >/dev/null 2>&1; then
      udevadm settle
    fi
    wait_for_partitions "$loop_dev" 3 4 || resize_die "rootfs-b/data partitions unavailable for $loop_dev"
    root_b_dev="$(partition_path "$loop_dev" 3)" || resize_die "could not find rootfs-b partition for $loop_dev"
    data_dev="$(partition_path "$loop_dev" 4)" || resize_die "could not find data partition for $loop_dev"
    mkfs.ext4 -F -L ARTEMIS-ROOT-B "$root_b_dev" >/dev/null
    mkfs.ext4 -F -L ARTEMIS-DATA "$data_dev" >/dev/null
  elif [ -n "$data_size" ]; then
    log "creating /data partition of $data_size"
    parted -s -a none "$loop_dev" -- mkpart primary ext4 "${data_start_sector}s" 100%
    if command -v partprobe >/dev/null 2>&1; then
      partprobe "$loop_dev" || true
    fi
    if command -v udevadm >/dev/null 2>&1; then
      udevadm settle
    fi
    wait_for_partitions "$loop_dev" 3 || resize_die "data partition unavailable for $loop_dev"
    data_dev="$(partition_path "$loop_dev" 3)" || resize_die "could not find data partition for $loop_dev"
    mkfs.ext4 -F -L ARTEMIS-DATA "$data_dev" >/dev/null
  fi

  losetup -d "$loop_dev"
  trap - RETURN ERR
}

prepare_chroot_runtime() {
  local root_dir="$1"
  local host_arch qemu_bin

  mkdir -p "$root_dir/dev" "$root_dir/dev/pts" "$root_dir/proc" "$root_dir/sys" "$root_dir/run"
  mount -t tmpfs -o mode=0755,nosuid tmpfs "$root_dir/dev"
  mkdir -p "$root_dir/dev/pts" "$root_dir/dev/shm"
  mknod -m 0666 "$root_dir/dev/null" c 1 3
  mknod -m 0666 "$root_dir/dev/zero" c 1 5
  mknod -m 0666 "$root_dir/dev/random" c 1 8
  mknod -m 0666 "$root_dir/dev/urandom" c 1 9
  mknod -m 0666 "$root_dir/dev/tty" c 5 0
  mknod -m 0600 "$root_dir/dev/console" c 5 1
  ln -s /proc/self/fd "$root_dir/dev/fd"
  ln -s /proc/self/fd/0 "$root_dir/dev/stdin"
  ln -s /proc/self/fd/1 "$root_dir/dev/stdout"
  ln -s /proc/self/fd/2 "$root_dir/dev/stderr"
  ln -s pts/ptmx "$root_dir/dev/ptmx"
  mount -t devpts -o gid=5,mode=0620,ptmxmode=0666 devpts "$root_dir/dev/pts"
  mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs "$root_dir/dev/shm"
  mount -t proc proc "$root_dir/proc"
  mount -t sysfs sysfs "$root_dir/sys"
  mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs "$root_dir/run"

  if [ -n "${ARTEMIS_BUILD_CACHE_DIR:-}" ]; then
    mkdir -p \
      "$ARTEMIS_BUILD_CACHE_DIR/apt/archives/partial" \
      "$ARTEMIS_BUILD_CACHE_DIR/app-assets" \
      "$ARTEMIS_BUILD_CACHE_DIR/guitarix" \
      "$ARTEMIS_BUILD_CACHE_DIR/npm" \
      "$ARTEMIS_BUILD_CACHE_DIR/pip" \
      "$ARTEMIS_BUILD_CACHE_DIR/xdg" \
      "$root_dir/run/artemis-build-cache/npm" \
      "$root_dir/run/artemis-build-cache/pip" \
      "$root_dir/run/artemis-build-cache/xdg" \
      "$root_dir/var/cache/apt/archives"
    mount --bind "$ARTEMIS_BUILD_CACHE_DIR/npm" "$root_dir/run/artemis-build-cache/npm"
    mount --bind "$ARTEMIS_BUILD_CACHE_DIR/pip" "$root_dir/run/artemis-build-cache/pip"
    mount --bind "$ARTEMIS_BUILD_CACHE_DIR/xdg" "$root_dir/run/artemis-build-cache/xdg"
    mount --bind "$ARTEMIS_BUILD_CACHE_DIR/apt/archives" "$root_dir/var/cache/apt/archives"
  fi

  if [ -f /etc/resolv.conf ]; then
    cp /etc/resolv.conf "$root_dir/etc/resolv.conf"
  fi

  host_arch="$(uname -m)"
  case "$host_arch" in
    aarch64|arm64)
      ;;
    *)
      qemu_bin="$(command -v qemu-aarch64-static || true)"
      [ -n "$qemu_bin" ] || die "qemu-aarch64-static is required when building ARM64 images on $host_arch"
      install -m 0755 "$qemu_bin" "$root_dir/usr/bin/qemu-aarch64-static"
      QEMU_INSTALLED=1
      ;;
  esac

  if ! "$SCRIPT_DIR/scripts/chroot_exec.sh" "$root_dir" /bin/true; then
    die "chroot smoke test failed; ensure binfmt for aarch64 is enabled on the host"
  fi
}

absolutize_env_path() {
  local name="$1"
  local value="${!name:-}"

  [ -n "$value" ] || return 0
  case "$value" in
    /*) ;;
    *) printf -v "$name" '%s/%s' "$(pwd -P)" "$value" ;;
  esac
  export "$name"
}

run_host_app_asset_builder() {
  local output_dir="$1"
  local build_user="${ARTEMIS_HOST_ASSET_USER:-}"
  local build_uid build_gid sudo_uid cache_subdir

  if [ -z "$build_user" ] && [ "$(id -u)" -eq 0 ] &&
     [ -n "${SUDO_USER:-}" ] && [ -n "${SUDO_UID:-}" ] &&
     [ "$SUDO_USER" != root ]; then
    sudo_uid="$(id -u "$SUDO_USER" 2>/dev/null || true)"
    if [ -n "$sudo_uid" ] && [ "$sudo_uid" = "$SUDO_UID" ] && [ "$sudo_uid" != "0" ]; then
      build_user="$SUDO_USER"
    fi
  fi

  if [ -z "$build_user" ]; then
    if [ "$(id -u)" -eq 0 ]; then
      warn "no non-root host asset user was detected; valid UI cache hits may be reused, but npm cache misses will fall back to the chroot"
    fi
    "$SCRIPT_DIR/scripts/prepare_app_assets.sh" "$output_dir"
    return
  fi

  require_cmd runuser
  build_uid="$(id -u "$build_user" 2>/dev/null || true)"
  build_gid="$(id -g "$build_user" 2>/dev/null || true)"
  [ -n "$build_uid" ] && [ -n "$build_gid" ] && [ "$build_uid" != "0" ] ||
    die "ARTEMIS_HOST_ASSET_USER must identify a non-root local user: $build_user"

  chown "$build_uid:$build_gid" "$output_dir"
  if [ -n "${ARTEMIS_BUILD_CACHE_DIR:-}" ]; then
    mkdir -p \
      "$ARTEMIS_BUILD_CACHE_DIR" \
      "$ARTEMIS_BUILD_CACHE_DIR/app-assets" \
      "$ARTEMIS_BUILD_CACHE_DIR/npm"
    for cache_subdir in app-assets npm; do
      if [ "$(stat -c '%u:%g' "$ARTEMIS_BUILD_CACHE_DIR/$cache_subdir")" != "$build_uid:$build_gid" ]; then
        chown -R "$build_uid:$build_gid" "$ARTEMIS_BUILD_CACHE_DIR/$cache_subdir"
      fi
    done
  fi

  log "building host UI assets as $build_user"
  runuser -u "$build_user" -- "$SCRIPT_DIR/scripts/prepare_app_assets.sh" "$output_dir"
}

validate_rauc_public_cert() {
  local path="$1"
  local label="$2"

  [ -f "$path" ] || die "$label not found: $path"
  if grep -q "PRIVATE KEY" "$path"; then
    die "$label must be a public certificate, not a private key: $path"
  fi
  grep -q "BEGIN CERTIFICATE" "$path" ||
    die "$label does not look like a PEM certificate: $path"
}

validate_rauc_private_key() {
  local path="$1"

  [ -f "$path" ] || die "RAUC signing key not found: $path"
  grep -q "PRIVATE KEY" "$path" ||
    die "RAUC signing key does not look like a PEM private key: $path"
}

validate_rauc_manifest_value() {
  local name="$1"
  local value="$2"

  case "$value" in
    ''|*[$'\n\r']*|*"'"*)
      die "invalid $name value"
      ;;
  esac
}

prepare_rauc_bundle_config() {
  case "$ARTEMIS_BUILD_RAUC_BUNDLE" in
    auto|'')
      if [ -n "${ARTEMIS_RAUC_BUNDLE_OUTPUT:-}" ] || [ "$ARTEMIS_AB_LAYOUT" = "1" ]; then
        export ARTEMIS_BUILD_RAUC_BUNDLE=1
      else
        export ARTEMIS_BUILD_RAUC_BUNDLE=0
      fi
      ;;
    0|1) ;;
    *) die "ARTEMIS_BUILD_RAUC_BUNDLE must be auto, 0, or 1" ;;
  esac

  [ "$ARTEMIS_BUILD_RAUC_BUNDLE" = "1" ] || return 0
  [ "$ARTEMIS_AB_LAYOUT" = "1" ] ||
    die "RAUC bundle creation requires --ab-layout or --ab-boot-layout so bundled slot configuration is concrete"

  if [ -z "${ARTEMIS_RAUC_BUNDLE_OUTPUT:-}" ]; then
    case "$OUTPUT_IMAGE" in
      *.img) export ARTEMIS_RAUC_BUNDLE_OUTPUT="${OUTPUT_IMAGE%.img}.raucb" ;;
      *) export ARTEMIS_RAUC_BUNDLE_OUTPUT="$OUTPUT_IMAGE.raucb" ;;
    esac
  else
    absolutize_env_path ARTEMIS_RAUC_BUNDLE_OUTPUT
  fi
  if [ -z "${ARTEMIS_RAUC_BUNDLE_VERSION:-}" ]; then
    export ARTEMIS_RAUC_BUNDLE_VERSION="$(basename "${ARTEMIS_RAUC_BUNDLE_OUTPUT%.raucb}")"
  fi
  if [ -z "${ARTEMIS_RAUC_CERT:-}" ]; then
    export ARTEMIS_RAUC_CERT="$ARTEMIS_RAUC_KEYRING"
  fi
  absolutize_env_path ARTEMIS_RAUC_CERT
  absolutize_env_path ARTEMIS_RAUC_KEY
  absolutize_env_path ARTEMIS_RAUC_INTERMEDIATE

  require_cmd rauc
  require_cmd dd
  require_cmd mksquashfs
  require_cmd sha256sum
  require_cmd stat
  validate_rauc_public_cert "$ARTEMIS_RAUC_CERT" "RAUC signing certificate"
  validate_rauc_private_key "$ARTEMIS_RAUC_KEY"
  if [ -n "${ARTEMIS_RAUC_INTERMEDIATE:-}" ]; then
    validate_rauc_public_cert "$ARTEMIS_RAUC_INTERMEDIATE" "RAUC intermediate certificate"
  fi
  validate_rauc_manifest_value ARTEMIS_RAUC_COMPATIBLE "${ARTEMIS_RAUC_COMPATIBLE:-artemis-cm5}"
  validate_rauc_manifest_value ARTEMIS_RAUC_BUNDLE_VERSION "$ARTEMIS_RAUC_BUNDLE_VERSION"

  case "$ARTEMIS_GENERATE_RELEASE_MANIFEST" in
    0|1) ;;
    *) die "ARTEMIS_GENERATE_RELEASE_MANIFEST must be 0 or 1" ;;
  esac
  [ "$ARTEMIS_GENERATE_RELEASE_MANIFEST" = "1" ] || return 0
  if [ -z "${ARTEMIS_RELEASE_MANIFEST_OUTPUT:-}" ]; then
    export ARTEMIS_RELEASE_MANIFEST_OUTPUT="${ARTEMIS_RAUC_BUNDLE_OUTPUT%.raucb}.release.json"
  else
    absolutize_env_path ARTEMIS_RELEASE_MANIFEST_OUTPUT
  fi
  validate_rauc_manifest_value ARTEMIS_RELEASE_CHANNEL "$ARTEMIS_RELEASE_CHANNEL"
  validate_rauc_manifest_value ARTEMIS_RELEASE_BUNDLE_URL \
    "${ARTEMIS_RELEASE_BUNDLE_URL:-$(basename "$ARTEMIS_RAUC_BUNDLE_OUTPUT")}"
  if [ -n "${ARTEMIS_RELEASE_NOTES_URL:-}" ]; then
    validate_rauc_manifest_value ARTEMIS_RELEASE_NOTES_URL "$ARTEMIS_RELEASE_NOTES_URL"
  fi
  require_cmd python3
}

prepare_release_notes_config() {
  require_cmd python3
  # Generate once, before assembling the image, and reuse in the public manifest.
  export ARTEMIS_BUILD_ID="${ARTEMIS_BUILD_ID:-$(python3 -c 'import uuid; print(uuid.uuid4())')}"
  if ! [[ "$ARTEMIS_BUILD_ID" =~ ^[a-zA-Z0-9][a-zA-Z0-9._:+-]{0,159}$ ]]; then
    die "ARTEMIS_BUILD_ID must be a non-empty build identifier (at most 160 characters)"
  fi
  if [ -z "${ARTEMIS_RELEASE_NOTES_VERSION:-}" ]; then
    if [ "$ARTEMIS_BUILD_RAUC_BUNDLE" = "1" ]; then
      export ARTEMIS_RELEASE_NOTES_VERSION="$ARTEMIS_RAUC_BUNDLE_VERSION"
    else
      export ARTEMIS_RELEASE_NOTES_VERSION="$(basename "${OUTPUT_IMAGE%.img}")"
    fi
  fi
  if [ -z "${ARTEMIS_RELEASE_NOTES_TEMPLATE:-}" ]; then
    export ARTEMIS_RELEASE_NOTES_TEMPLATE="$REPO_ROOT/RELEASE_NOTES.md"
  else
    absolutize_env_path ARTEMIS_RELEASE_NOTES_TEMPLATE
  fi
  [ -f "$ARTEMIS_RELEASE_NOTES_TEMPLATE" ] || die "release notes template does not exist: $ARTEMIS_RELEASE_NOTES_TEMPLATE"
  validate_rauc_manifest_value ARTEMIS_RELEASE_NOTES_VERSION "$ARTEMIS_RELEASE_NOTES_VERSION"
  require_cmd python3
}

prepare_github_ssh_config() {
  case "${ARTEMIS_ENABLE_GITHUB_SSH,,}" in
    0|false|no|'') ;;
    *) die "GitHub SSH credentials cannot be included in any build" ;;
  esac
  if [ "${#GITHUB_SSH_KEYS[@]}" -gt 0 ] || [ "${#GITHUB_SSH_KEY_DATA[@]}" -gt 0 ]; then
    die "GitHub SSH credentials cannot be included in any build"
  fi
  export ARTEMIS_ENABLE_GITHUB_SSH=0 ARTEMIS_GITHUB_SSH_KEY_COUNT=0
}

mount_tree_has_mounts() {
  local mount_dir="$1"

  awk -v mount_dir="$mount_dir" '
    $5 == mount_dir || index($5, mount_dir "/") == 1 {
      found = 1
    }
    END {
      exit !found
    }
  ' /proc/self/mountinfo
}

export ARTEMIS_BUILD_PROFILE="${ARTEMIS_BUILD_PROFILE:-default}"
SD_PROFILE_CONFLICT=""
INPUT_IMAGE=""
OUTPUT_IMAGE=""
BUILD_SUCCEEDED=0
MOUNT_DIR=""
PREPARED_APP_ASSETS_DIR=""
QEMU_INSTALLED=0
IMAGE_SIZE="${ARTEMIS_IMAGE_SIZE:-10G}"
IMAGE_SIZE_EXPLICIT=0
if [ "${ARTEMIS_IMAGE_SIZE+x}" = "x" ]; then
  IMAGE_SIZE_EXPLICIT=1
fi
export ARTEMIS_AUTO_STORAGE=0
DATA_PARTITION_SIZE="${ARTEMIS_DATA_PARTITION_SIZE:-4G}"
export ARTEMIS_USB_TRANSFER_SIZE="${ARTEMIS_USB_TRANSFER_SIZE:-2G}"
export ARTEMIS_AB_LAYOUT="${ARTEMIS_AB_LAYOUT:-0}"
export ARTEMIS_AB_BOOT_LAYOUT="${ARTEMIS_AB_BOOT_LAYOUT:-0}"
export ARTEMIS_IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
export ARTEMIS_IMAGE_PASSWORD="${ARTEMIS_IMAGE_PASSWORD:-}"
export ARTEMIS_IMAGE_HOSTNAME="${ARTEMIS_IMAGE_HOSTNAME:-artemis}"
export ARTEMIS_CLOCK_SPEED="${ARTEMIS_CLOCK_SPEED:-2.4GHz}"
export ARTEMIS_WAYLAND_TRANSFORM="${ARTEMIS_WAYLAND_TRANSFORM:-270}"
export ARTEMIS_DISPLAY_TYPE="${ARTEMIS_DISPLAY_TYPE:-B}"
export ARTEMIS_AUDIO_CODEC="${ARTEMIS_AUDIO_CODEC:-cs4282p}"
export ARTEMIS_JACK_PROFILE="${ARTEMIS_JACK_PROFILE:-32/2}"
export ARTEMIS_NAM_COMPUTE_PROFILE="${ARTEMIS_NAM_COMPUTE_PROFILE:-a2-full}"
export ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN="${ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN:-}"
export ARTEMIS_RT_KERNEL="${ARTEMIS_RT_KERNEL:-0}"
export ARTEMIS_KERNEL_RELEASE="${ARTEMIS_KERNEL_RELEASE:-}"
export ARTEMIS_PCM3060_CODEC_REF="${ARTEMIS_PCM3060_CODEC_REF:-auto}"
export ARTEMIS_CS4282P_CODEC_REF="${ARTEMIS_CS4282P_CODEC_REF:-0e35b9b6ec0ffcc5e23cbdec09f5c622ad532b53}"
export ARTEMIS_SKIP_APP_INIT="${ARTEMIS_SKIP_APP_INIT:-0}"
export ARTEMIS_ENABLE_KIOSK="${ARTEMIS_ENABLE_KIOSK:-1}"
export ARTEMIS_APT_FULL_UPGRADE="${ARTEMIS_APT_FULL_UPGRADE:-0}"
export ARTEMIS_APP_BUILD_MODE="${ARTEMIS_APP_BUILD_MODE:-auto}"
if [ "${ARTEMIS_BUILD_CACHE_DIR+x}" != "x" ]; then
  export ARTEMIS_BUILD_CACHE_DIR="$REPO_ROOT/build/cache"
fi
export ARTEMIS_GUITARIX_PACKAGE="${ARTEMIS_GUITARIX_PACKAGE:-}"
export ARTEMIS_GUITARIX_COMMIT="${ARTEMIS_GUITARIX_COMMIT:-}"
export ARTEMIS_GUITARIX_BUILD_FROM_SOURCE="${ARTEMIS_GUITARIX_BUILD_FROM_SOURCE:-0}"
export ARTEMIS_GUITARIX_OPTIMIZATION="${ARTEMIS_GUITARIX_OPTIMIZATION:-1}"
export ARTEMIS_GUITARIX_TARGET_CPU="${ARTEMIS_GUITARIX_TARGET_CPU:-cortex-a76}"
export ARTEMIS_GUITARIX_SOURCE_INTEGRATION="${ARTEMIS_GUITARIX_SOURCE_INTEGRATION:-nam-a2-runtime-v1}"
export ARTEMIS_SURGE_PACKAGE="${ARTEMIS_SURGE_PACKAGE:-}"
export ARTEMIS_SURGE_COMMIT="${ARTEMIS_SURGE_COMMIT:-}"
export ARTEMIS_SURGE_BUILD_FROM_SOURCE="${ARTEMIS_SURGE_BUILD_FROM_SOURCE:-0}"
export ARTEMIS_SURGE_VERSION="${ARTEMIS_SURGE_VERSION:-1.3.4}"
export ARTEMIS_SURGE_PACKAGE_REVISION="${ARTEMIS_SURGE_PACKAGE_REVISION:-1}"
export ARTEMIS_SURGE_BUILD_PROFILE="${ARTEMIS_SURGE_BUILD_PROFILE:-artemis-cm5-cortex-a76}"
export ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB="${ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB:-600}"
export ARTEMIS_SURGE_OPTIONAL="${ARTEMIS_SURGE_OPTIONAL:-1}"
export ARTEMIS_READONLY_ROOT="${ARTEMIS_READONLY_ROOT:-0}"
export ARTEMIS_ENABLE_GITHUB_SSH="${ARTEMIS_ENABLE_GITHUB_SSH:-0}"
export ARTEMIS_GITHUB_KNOWN_HOSTS="${ARTEMIS_GITHUB_KNOWN_HOSTS:-$REPO_ROOT/build/config/github-known-hosts}"
export ARTEMIS_RAUC_KEYRING="${ARTEMIS_RAUC_KEYRING:-$REPO_ROOT/build/keyring/rauc-dev.cert.pem}"
export ARTEMIS_BUILD_RAUC_BUNDLE="${ARTEMIS_BUILD_RAUC_BUNDLE:-auto}"
export ARTEMIS_RAUC_BUNDLE_OUTPUT="${ARTEMIS_RAUC_BUNDLE_OUTPUT:-}"
export ARTEMIS_RAUC_BUNDLE_VERSION="${ARTEMIS_RAUC_BUNDLE_VERSION:-}"
export ARTEMIS_RAUC_CERT="${ARTEMIS_RAUC_CERT:-}"
export ARTEMIS_RAUC_KEY="${ARTEMIS_RAUC_KEY:-$HOME/.config/artemis/signing/rauc-dev.key.pem}"
export ARTEMIS_RAUC_INTERMEDIATE="${ARTEMIS_RAUC_INTERMEDIATE:-}"
export ARTEMIS_GENERATE_RELEASE_MANIFEST="${ARTEMIS_GENERATE_RELEASE_MANIFEST:-1}"
export ARTEMIS_RELEASE_MANIFEST_OUTPUT="${ARTEMIS_RELEASE_MANIFEST_OUTPUT:-}"
export ARTEMIS_RELEASE_CHANNEL="${ARTEMIS_RELEASE_CHANNEL:-development}"
export ARTEMIS_RELEASE_BUNDLE_URL="${ARTEMIS_RELEASE_BUNDLE_URL:-}"
export ARTEMIS_RELEASE_NOTES_URL="${ARTEMIS_RELEASE_NOTES_URL:-}"
export ARTEMIS_RELEASE_NOTES_TEMPLATE="${ARTEMIS_RELEASE_NOTES_TEMPLATE:-}"
export ARTEMIS_RELEASE_NOTES_VERSION="${ARTEMIS_RELEASE_NOTES_VERSION:-}"
export ARTEMIS_REPO_ROOT="$REPO_ROOT"
GITHUB_SSH_KEYS=()
GITHUB_SSH_KEY_DATA=()
if [ -n "${ARTEMIS_GITHUB_SSH_KEY:-}" ]; then
  GITHUB_SSH_KEYS+=("$ARTEMIS_GITHUB_SSH_KEY")
fi

while [ "$#" -gt 0 ]; do
  case "$1" in
    --profile)
      [ -n "${2:-}" ] || die "--profile requires a name"
      export ARTEMIS_BUILD_PROFILE="$2"
      shift 2
      ;;
    --input)
      INPUT_IMAGE="${2:-}"
      shift 2
      ;;
    --output)
      OUTPUT_IMAGE="${2:-}"
      shift 2
      ;;
    --image-size)
      IMAGE_SIZE="${2:-}"
      IMAGE_SIZE_EXPLICIT=1
      shift 2
      ;;
    --auto-storage)
      export ARTEMIS_AUTO_STORAGE=1
      shift
      ;;
    --data-size)
      DATA_PARTITION_SIZE="${2:-}"
      shift 2
      ;;
    --usb-transfer-size)
      [ -n "${2:-}" ] || die "--usb-transfer-size requires a size"
      export ARTEMIS_USB_TRANSFER_SIZE="$2"
      shift 2
      ;;
    --no-usb-transfer)
      export ARTEMIS_USB_TRANSFER_SIZE=""
      shift
      ;;
    --no-resize)
      SD_PROFILE_CONFLICT="$1"
      IMAGE_SIZE=""
      IMAGE_SIZE_EXPLICIT=1
      shift
      ;;
    --no-data-partition)
      SD_PROFILE_CONFLICT="$1"
      DATA_PARTITION_SIZE=""
      shift
      ;;
    --ab-layout)
      export ARTEMIS_AB_LAYOUT=1
      shift
      ;;
    --ab-boot-layout)
      export ARTEMIS_AB_BOOT_LAYOUT=1
      export ARTEMIS_AB_LAYOUT=1
      shift
      ;;
    --single-rootfs)
      SD_PROFILE_CONFLICT="$1"
      export ARTEMIS_AB_LAYOUT=0
      export ARTEMIS_AB_BOOT_LAYOUT=0
      shift
      ;;
    --read-only-root)
      export ARTEMIS_READONLY_ROOT=1
      shift
      ;;
    --writable-root)
      SD_PROFILE_CONFLICT="$1"
      export ARTEMIS_READONLY_ROOT=0
      shift
      ;;
    --user)
      export ARTEMIS_IMAGE_USER="${2:-}"
      shift 2
      ;;
    --password)
      export ARTEMIS_IMAGE_PASSWORD="${2:-}"
      shift 2
      ;;
    --hostname)
      export ARTEMIS_IMAGE_HOSTNAME="${2:-}"
      shift 2
      ;;
    --clock-speed)
      export ARTEMIS_CLOCK_SPEED="${2:-}"
      shift 2
      ;;
    --wayland-transform)
      export ARTEMIS_WAYLAND_TRANSFORM="${2:-}"
      shift 2
      ;;
    --display-type)
      export ARTEMIS_DISPLAY_TYPE="${2:-}"
      shift 2
      ;;
    --audio-codec)
      export ARTEMIS_AUDIO_CODEC="${2:-}"
      shift 2
      ;;
    --no-audio-codec)
      export ARTEMIS_AUDIO_CODEC=none
      shift
      ;;
    --jack-profile)
      [ -n "${2:-}" ] || die "--jack-profile requires frames/periods"
      export ARTEMIS_JACK_PROFILE="$2"
      shift 2
      ;;
    --audio-irq-pattern)
      export ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN="${2:-}"
      shift 2
      ;;
    --rt-kernel)
      export ARTEMIS_RT_KERNEL=1
      shift
      ;;
    --no-rt-kernel)
      export ARTEMIS_RT_KERNEL=0
      shift
      ;;
    --kernel-release)
      export ARTEMIS_KERNEL_RELEASE="${2:-}"
      shift 2
      ;;
    --pcm3060-codec-ref)
      export ARTEMIS_PCM3060_CODEC_REF="${2:-}"
      shift 2
      ;;
    --cs4282p-codec-ref)
      export ARTEMIS_CS4282P_CODEC_REF="${2:-}"
      shift 2
      ;;
    --node-setup-script)
      export ARTEMIS_NODE_SETUP_SCRIPT="${2:-}"
      shift 2
      ;;
    --app-build)
      export ARTEMIS_APP_BUILD_MODE="${2:-}"
      shift 2
      ;;
    --build-cache-dir)
      export ARTEMIS_BUILD_CACHE_DIR="${2:-}"
      shift 2
      ;;
    --no-build-cache)
      export ARTEMIS_BUILD_CACHE_DIR=""
      shift
      ;;
    --guitarix-package)
      export ARTEMIS_GUITARIX_PACKAGE="${2:-}"
      shift 2
      ;;
    --build-guitarix-from-source)
      export ARTEMIS_GUITARIX_BUILD_FROM_SOURCE=1
      shift
      ;;
    --surge-package)
      export ARTEMIS_SURGE_PACKAGE="${2:-}"
      shift 2
      ;;
    --build-surge-from-source)
      export ARTEMIS_SURGE_BUILD_FROM_SOURCE=1
      shift
      ;;
    --enable-github-ssh)
      export ARTEMIS_ENABLE_GITHUB_SSH=1
      shift
      ;;
    --github-ssh-key)
      [ -n "${2:-}" ] || die "--github-ssh-key requires a private key path"
      GITHUB_SSH_KEYS+=("$2")
      export ARTEMIS_ENABLE_GITHUB_SSH=1
      shift 2
      ;;
    --github-ssh-key-data)
      [ -n "${2:-}" ] || die "--github-ssh-key-data requires private key contents"
      GITHUB_SSH_KEY_DATA+=("$2")
      export ARTEMIS_ENABLE_GITHUB_SSH=1
      shift 2
      ;;
    --rauc-keyring)
      export ARTEMIS_RAUC_KEYRING="${2:-}"
      shift 2
      ;;
    --rauc-bundle)
      export ARTEMIS_BUILD_RAUC_BUNDLE=1
      shift
      ;;
    --no-rauc-bundle)
      export ARTEMIS_BUILD_RAUC_BUNDLE=0
      shift
      ;;
    --rauc-bundle-output)
      export ARTEMIS_RAUC_BUNDLE_OUTPUT="${2:-}"
      export ARTEMIS_BUILD_RAUC_BUNDLE=1
      shift 2
      ;;
    --rauc-bundle-version)
      export ARTEMIS_RAUC_BUNDLE_VERSION="${2:-}"
      shift 2
      ;;
    --rauc-cert)
      export ARTEMIS_RAUC_CERT="${2:-}"
      shift 2
      ;;
    --rauc-key)
      export ARTEMIS_RAUC_KEY="${2:-}"
      shift 2
      ;;
    --rauc-intermediate)
      export ARTEMIS_RAUC_INTERMEDIATE="${2:-}"
      shift 2
      ;;
    --release-manifest-output)
      export ARTEMIS_RELEASE_MANIFEST_OUTPUT="${2:-}"
      export ARTEMIS_BUILD_RAUC_BUNDLE=1
      shift 2
      ;;
    --release-channel)
      export ARTEMIS_RELEASE_CHANNEL="${2:-}"
      shift 2
      ;;
    --release-bundle-url)
      export ARTEMIS_RELEASE_BUNDLE_URL="${2:-}"
      shift 2
      ;;
    --release-notes-url)
      export ARTEMIS_RELEASE_NOTES_URL="${2:-}"
      shift 2
      ;;
    --release-notes)
      export ARTEMIS_RELEASE_NOTES_TEMPLATE="${2:-}"
      shift 2
      ;;
    --no-release-manifest)
      export ARTEMIS_GENERATE_RELEASE_MANIFEST=0
      shift
      ;;
    --skip-app-init)
      export ARTEMIS_SKIP_APP_INIT=1
      shift
      ;;
    --no-kiosk)
      export ARTEMIS_ENABLE_KIOSK=0
      shift
      ;;
    --no-full-upgrade)
      export ARTEMIS_APT_FULL_UPGRADE=0
      shift
      ;;
    --full-upgrade)
      export ARTEMIS_APT_FULL_UPGRADE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage >&2
      die "unknown option: $1"
      ;;
  esac
done

case "$ARTEMIS_BUILD_PROFILE" in
  default) ;;
  sd-production)
    [ -z "$SD_PROFILE_CONFLICT" ] || die "sd-production conflicts with $SD_PROFILE_CONFLICT"
    export ARTEMIS_AB_LAYOUT=1 ARTEMIS_AB_BOOT_LAYOUT=1 ARTEMIS_READONLY_ROOT=1
    export ARTEMIS_RAUC_BOOTLOADER=custom ARTEMIS_RAUC_ACTIVATE_INSTALLED=true
    ;;
  *) die "unknown build profile: $ARTEMIS_BUILD_PROFILE" ;;
esac

[ -n "$INPUT_IMAGE" ] || { usage >&2; die "--input is required"; }
[ -n "$OUTPUT_IMAGE" ] || { usage >&2; die "--output is required"; }
case "${ARTEMIS_RAUC_KEYRING:-}" in
  '') die "--rauc-keyring is required" ;;
  /*) ;;
  *) export ARTEMIS_RAUC_KEYRING="$(pwd -P)/$ARTEMIS_RAUC_KEYRING" ;;
esac

require_linux
require_root
require_cmd cp
require_cmd curl
require_cmd dpkg-deb
require_cmd find
require_cmd git
require_cmd mount
require_cmd mountpoint
require_cmd blkid
require_cmd numfmt
require_cmd realpath
require_cmd rsync
require_cmd stat
require_cmd truncate

validate_user_name "$ARTEMIS_IMAGE_USER"
validate_audio_codec_name "$ARTEMIS_AUDIO_CODEC"
case "$ARTEMIS_JACK_PROFILE" in
  32/2|64/2|128/2|128/3|256/2) ;;
  *) die "--jack-profile must be 32/2, 64/2, 128/2, 128/3, or 256/2" ;;
esac
[ "${#ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN}" -le 256 ] ||
  die "--audio-irq-pattern must be at most 256 characters"
case "$ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN" in
  *[[:space:]\'\"\\]*)
    die "--audio-irq-pattern cannot contain whitespace, quotes, or backslashes"
    ;;
esac
clock_speed_to_mhz "$ARTEMIS_CLOCK_SPEED" >/dev/null ||
  die "--clock-speed must be a positive GHz or MHz value, for example 2.4GHz or 2400MHz"
case "$ARTEMIS_APP_BUILD_MODE" in
  auto|host|chroot) ;;
  *) die "--app-build must be auto, host, or chroot" ;;
esac
case "$ARTEMIS_APT_FULL_UPGRADE" in
  0|1) ;;
  *) die "ARTEMIS_APT_FULL_UPGRADE must be 0 or 1" ;;
esac
case "$ARTEMIS_GUITARIX_BUILD_FROM_SOURCE" in
  0|1) ;;
  *) die "ARTEMIS_GUITARIX_BUILD_FROM_SOURCE must be 0 or 1" ;;
esac
case "$ARTEMIS_SURGE_BUILD_FROM_SOURCE:$ARTEMIS_SURGE_OPTIONAL" in
  0:0|0:1|1:0|1:1) ;;
  *) die "ARTEMIS_SURGE_BUILD_FROM_SOURCE and ARTEMIS_SURGE_OPTIONAL must be 0 or 1" ;;
esac
case "$ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB" in
  ''|*[!0-9]*) die "ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB must be a positive integer" ;;
esac
[ "$ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB" -gt 0 ] || die "ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB must be positive"
if [ "$ARTEMIS_SURGE_BUILD_FROM_SOURCE" = "1" ] || [ -n "$ARTEMIS_SURGE_PACKAGE" ]; then
  # install_surge.sh reads Debian package metadata on the host before it
  # mounts or mutates an image. Check this here so a missing host tool cannot
  # waste an otherwise reusable Guitarix build.
  require_cmd dpkg-deb
fi
case "$ARTEMIS_GUITARIX_OPTIMIZATION:$ARTEMIS_GUITARIX_TARGET_CPU" in
  0:*|1:cortex-a76) ;;
  *) die "optimized Guitarix images require ARTEMIS_GUITARIX_TARGET_CPU=cortex-a76" ;;
esac
if [ -n "$ARTEMIS_BUILD_CACHE_DIR" ]; then
  absolutize_env_path ARTEMIS_BUILD_CACHE_DIR
  export ARTEMIS_BUILD_CACHE_DIR="$(realpath -m -- "$ARTEMIS_BUILD_CACHE_DIR")"
  case "$ARTEMIS_BUILD_CACHE_DIR" in
    /|/tmp|/var/tmp|"$REPO_ROOT"|"$REPO_ROOT/build")
      die "--build-cache-dir must name a dedicated cache directory, not $ARTEMIS_BUILD_CACHE_DIR"
      ;;
    /bin|/bin/*|/boot|/boot/*|/dev|/dev/*|/etc|/etc/*|/lib|/lib/*|/lib32|/lib32/*|/lib64|/lib64/*|/proc|/proc/*|/run|/run/*|/sbin|/sbin/*|/sys|/sys/*|/usr|/usr/*)
      die "--build-cache-dir cannot be inside a host system directory: $ARTEMIS_BUILD_CACHE_DIR"
      ;;
  esac
fi
if [ -n "$ARTEMIS_GUITARIX_PACKAGE" ]; then
  absolutize_env_path ARTEMIS_GUITARIX_PACKAGE
  [ -f "$ARTEMIS_GUITARIX_PACKAGE" ] || die "Guitarix package not found: $ARTEMIS_GUITARIX_PACKAGE"
fi
if [ -n "$ARTEMIS_SURGE_PACKAGE" ]; then
  absolutize_env_path ARTEMIS_SURGE_PACKAGE
  [ -f "$ARTEMIS_SURGE_PACKAGE" ] || die "Surge package not found: $ARTEMIS_SURGE_PACKAGE"
fi
if [ "${ARTEMIS_GUITARIX_CACHE_DIR+x}" != "x" ]; then
  if [ -n "$ARTEMIS_BUILD_CACHE_DIR" ]; then
    export ARTEMIS_GUITARIX_CACHE_DIR="$ARTEMIS_BUILD_CACHE_DIR/guitarix"
  else
    export ARTEMIS_GUITARIX_CACHE_DIR=""
  fi
elif [ -n "$ARTEMIS_GUITARIX_CACHE_DIR" ]; then
  absolutize_env_path ARTEMIS_GUITARIX_CACHE_DIR
fi
if [ "${ARTEMIS_SURGE_CACHE_DIR+x}" != "x" ]; then
  if [ -n "$ARTEMIS_BUILD_CACHE_DIR" ]; then
    export ARTEMIS_SURGE_CACHE_DIR="$ARTEMIS_BUILD_CACHE_DIR/surge"
  else
    export ARTEMIS_SURGE_CACHE_DIR=""
  fi
elif [ -n "$ARTEMIS_SURGE_CACHE_DIR" ]; then
  absolutize_env_path ARTEMIS_SURGE_CACHE_DIR
fi
case "$ARTEMIS_AB_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_LAYOUT must be 0 or 1" ;;
esac
case "$ARTEMIS_AB_BOOT_LAYOUT" in
  0|1) ;;
  *) die "ARTEMIS_AB_BOOT_LAYOUT must be 0 or 1" ;;
esac
if [ "$ARTEMIS_AB_BOOT_LAYOUT" = "1" ]; then
  export ARTEMIS_AB_LAYOUT=1
fi
if [ "$ARTEMIS_AUTO_STORAGE" = 1 ]; then
  [[ "$ARTEMIS_AB_BOOT_LAYOUT" == 1 && ( "$ARTEMIS_RT_KERNEL" == 1 || -n "$ARTEMIS_KERNEL_RELEASE" ) ]] ||
    die "--auto-storage requires --ab-boot-layout and a pinned kernel"
  [ "${ARTEMIS_DATA_ROOT:-/data/artemis}" = /data/artemis ] || die "--auto-storage requires /data/artemis"
  export ARTEMIS_USB_GROWTH_PERCENT="${ARTEMIS_USB_GROWTH_PERCENT-75}"
  [[ "$ARTEMIS_USB_GROWTH_PERCENT" =~ ^0*([0-9]{1,2}|100)$ ]] ||
    die "ARTEMIS_USB_GROWTH_PERCENT must be an integer from 0 to 100"
  [[ "${ARTEMIS_USB_TRANSFER_RESERVE_BYTES-536870912}" =~ ^[0-9]+$ ]] ||
    die "ARTEMIS_USB_TRANSFER_RESERVE_BYTES must be a byte count"
fi
case "$ARTEMIS_READONLY_ROOT" in
  0|1) ;;
  *) die "ARTEMIS_READONLY_ROOT must be 0 or 1" ;;
esac
case "$ARTEMIS_RT_KERNEL" in
  0|1) ;;
  *) die "ARTEMIS_RT_KERNEL must be 0 or 1" ;;
esac
[ -f "$INPUT_IMAGE" ] || die "input image not found: $INPUT_IMAGE"
if [ "$ARTEMIS_ENABLE_KIOSK" = "1" ] && [ "$ARTEMIS_SKIP_APP_INIT" = "1" ]; then
  die "--skip-app-init cannot be used with the kiosk enabled; use --no-kiosk for a non-bootable development image"
fi
if [ "$ARTEMIS_AB_LAYOUT" = "1" ] && [ -z "$IMAGE_SIZE" ]; then
  die "--ab-layout cannot be used with --no-resize"
fi
if [ "$ARTEMIS_AB_LAYOUT" = "1" ] && [ -z "$DATA_PARTITION_SIZE" ]; then
  die "--ab-layout requires the /data partition; remove --no-data-partition"
fi
if [ "$ARTEMIS_AB_LAYOUT" = "1" ] && [ "$IMAGE_SIZE_EXPLICIT" = "0" ]; then
  if [ "$ARTEMIS_AB_BOOT_LAYOUT" = "1" ]; then
    IMAGE_SIZE="${ARTEMIS_AB_BOOT_IMAGE_SIZE:-19G}"
  else
    IMAGE_SIZE="${ARTEMIS_AB_IMAGE_SIZE:-18G}"
  fi
fi
if [ -z "$IMAGE_SIZE" ] && [ -n "$DATA_PARTITION_SIZE" ]; then
  die "--no-resize cannot create the /data partition; also pass --no-data-partition or choose --image-size"
fi
if [ -n "$DATA_PARTITION_SIZE" ]; then
  export ARTEMIS_REQUIRE_DATA_PARTITION=1
else
  export ARTEMIS_REQUIRE_DATA_PARTITION=0
fi
if [ -n "$ARTEMIS_USB_TRANSFER_SIZE" ] && [ "$ARTEMIS_USB_TRANSFER_SIZE" != "0" ]; then
  [ "$ARTEMIS_REQUIRE_DATA_PARTITION" = "1" ] ||
    die "USB transfer requires the /data partition; remove --no-data-partition or pass --no-usb-transfer"
  usb_transfer_bytes="$(size_to_bytes "$ARTEMIS_USB_TRANSFER_SIZE")" ||
    die "invalid --usb-transfer-size value: $ARTEMIS_USB_TRANSFER_SIZE"
  [ "$usb_transfer_bytes" -gt 0 ] || die "--usb-transfer-size must be greater than zero"
fi
if [ "$ARTEMIS_READONLY_ROOT" = "1" ] && [ "$ARTEMIS_REQUIRE_DATA_PARTITION" != "1" ]; then
  die "--read-only-root requires the /data partition; remove --no-data-partition"
fi

INPUT_IMAGE="$(cd "$(dirname "$INPUT_IMAGE")" && pwd -P)/$(basename "$INPUT_IMAGE")"
mkdir -p "$(dirname "$OUTPUT_IMAGE")"
OUTPUT_IMAGE="$(cd "$(dirname "$OUTPUT_IMAGE")" && pwd -P)/$(basename "$OUTPUT_IMAGE")"
prepare_github_ssh_config
validate_rauc_public_cert "$ARTEMIS_RAUC_KEYRING" "RAUC keyring"
prepare_rauc_bundle_config
prepare_release_notes_config

guitarix_source="${ARTEMIS_GUITARIX_SOURCE:-$REPO_ROOT/src/guitarix}"
if [ "$ARTEMIS_GUITARIX_BUILD_FROM_SOURCE" = "1" ]; then
  [ -f "$guitarix_source/trunk/wscript" ] ||
    die "Guitarix source not found: $guitarix_source"
  if [ -n "$(git -C "$guitarix_source" status --porcelain --ignore-submodules=none 2>/dev/null)" ]; then
    die "Guitarix source tree or one of its submodules is dirty; commit or stash changes before building an image"
  fi
  guitarix_source_commit="$(git -C "$guitarix_source" rev-parse HEAD 2>/dev/null || true)"
  [ -n "$guitarix_source_commit" ] ||
    die "could not determine Guitarix source commit at $guitarix_source"
  if [ -n "$ARTEMIS_GUITARIX_COMMIT" ] &&
     [ "$ARTEMIS_GUITARIX_COMMIT" != "$guitarix_source_commit" ]; then
    die "Guitarix source commit $guitarix_source_commit does not match locked commit $ARTEMIS_GUITARIX_COMMIT"
  fi
  "$SCRIPT_DIR/scripts/verify_guitarix_source.sh" \
    "$guitarix_source" "$guitarix_source_commit"
  export ARTEMIS_GUITARIX_COMMIT="$guitarix_source_commit"
fi

if [ "$ARTEMIS_GUITARIX_BUILD_FROM_SOURCE" != "1" ] &&
   [ -z "$ARTEMIS_GUITARIX_PACKAGE" ]; then
  guitarix_commit="$ARTEMIS_GUITARIX_COMMIT"
  if [ -z "$guitarix_commit" ] && [ -f "$guitarix_source/trunk/wscript" ]; then
    guitarix_commit="$(git -C "$guitarix_source" rev-parse HEAD 2>/dev/null || true)"
  fi
  [ -n "$guitarix_commit" ] ||
    die "ARTEMIS_GUITARIX_COMMIT is required to select a cached package when Guitarix source is not materialized"
  export ARTEMIS_GUITARIX_COMMIT="$guitarix_commit"
  guitarix_short_commit="${guitarix_commit:0:12}"
  guitarix_version="${ARTEMIS_GUITARIX_VERSION:-0.47.1}"
  guitarix_revision="${ARTEMIS_GUITARIX_PACKAGE_REVISION:-3}"
  if [ "$ARTEMIS_GUITARIX_OPTIMIZATION" = "1" ]; then
    guitarix_default_profile=artemis-cm5-cortex-a76
  else
    guitarix_default_profile=artemis-cm5-generic
  fi
  guitarix_profile="${ARTEMIS_GUITARIX_BUILD_PROFILE:-$guitarix_default_profile}"
  guitarix_package_name="artemis-guitarix_${guitarix_version}+artemis${guitarix_revision}.g${guitarix_short_commit}.${guitarix_profile}_arm64.deb"
  guitarix_artifact_found=0
  for guitarix_dir in \
    "${ARTEMIS_GUITARIX_ARTIFACTS_DIR:-$REPO_ROOT/build/artifacts/guitarix}" \
    "${ARTEMIS_GUITARIX_CACHE_DIR:-}"; do
    [ -n "$guitarix_dir" ] && [ -d "$guitarix_dir" ] || continue
    if find "$guitarix_dir" -maxdepth 3 -type f -name "$guitarix_package_name" -print -quit | grep -q .; then
      guitarix_artifact_found=1
      break
    fi
  done
  if [ "$guitarix_artifact_found" != "1" ]; then
    die "required Guitarix package $guitarix_package_name was not found; build it once with build/scripts/build_guitarix_package.sh, pass --guitarix-package, or explicitly pass --build-guitarix-from-source"
  fi
fi

cleanup() {
  set +e
  if [ "$QEMU_INSTALLED" = "1" ] && [ -n "${ROOT_DIR:-}" ]; then
    rm -f "$ROOT_DIR/usr/bin/qemu-aarch64-static"
    QEMU_INSTALLED=0
  fi
  if [ -n "${MOUNT_DIR:-}" ] && [ -f "$MOUNT_DIR/.artemis-mount.env" ]; then
    "$SCRIPT_DIR/scripts/unmount_image.sh" "$MOUNT_DIR"
  fi
  if [ -n "${MOUNT_DIR:-}" ]; then
    if mount_tree_has_mounts "$MOUNT_DIR"; then
      warn "leaving temporary mount directory with active mounts: $MOUNT_DIR"
    else
      rm -rf "$MOUNT_DIR"
    fi
  fi
  if [ "$BUILD_SUCCEEDED" != "1" ] &&
     [ -n "${OUTPUT_IMAGE:-}" ] &&
     [ -f "$OUTPUT_IMAGE" ]; then
    if [ "${ARTEMIS_ENABLE_GITHUB_SSH:-0}" = "1" ]; then
      rm -f "$OUTPUT_IMAGE"
      warn "removed credential-bearing incomplete image: $OUTPUT_IMAGE"
    elif [ "${ARTEMIS_REMOVE_FAILED_IMAGE:-0}" = "1" ]; then
      rm -f "$OUTPUT_IMAGE"
      warn "removed incomplete image: $OUTPUT_IMAGE"
    elif [ "${ARTEMIS_KEEP_FAILED_IMAGE:-0}" = "1" ]; then
      warn "kept incomplete image: $OUTPUT_IMAGE"
    else
      local failed_image="${OUTPUT_IMAGE%.img}.failed.img"
      [ "$failed_image" != "$OUTPUT_IMAGE" ] || failed_image="$OUTPUT_IMAGE.failed"
      mv -f "$OUTPUT_IMAGE" "$failed_image"
      warn "preserved incomplete image for debugging: $failed_image"
    fi
  fi
  if [ -n "${PREPARED_APP_ASSETS_DIR:-}" ]; then
    rm -rf "$PREPARED_APP_ASSETS_DIR"
  fi
}
trap cleanup EXIT

if [ "$ARTEMIS_APP_BUILD_MODE" != "chroot" ]; then
  PREPARED_APP_ASSETS_DIR="$(mktemp -d /tmp/artemis-prepared-app-assets.XXXXXX)"
  set +e
  run_host_app_asset_builder "$PREPARED_APP_ASSETS_DIR"
  app_assets_status="$?"
  set -e
  case "$app_assets_status" in
    0)
      export ARTEMIS_APP_ASSETS_DIR="$PREPARED_APP_ASSETS_DIR"
      ;;
    20)
      if [ "$ARTEMIS_APP_BUILD_MODE" != "auto" ]; then
        die "host application asset build was required but unavailable"
      fi
      rm -rf "$PREPARED_APP_ASSETS_DIR"
      PREPARED_APP_ASSETS_DIR=""
      unset ARTEMIS_APP_ASSETS_DIR
      warn "falling back to application builds inside the target chroot"
      ;;
    *)
      die "application asset preparation failed with status $app_assets_status"
      ;;
  esac
else
  unset ARTEMIS_APP_ASSETS_DIR
fi

copy_output_image "$INPUT_IMAGE" "$OUTPUT_IMAGE"
resize_output_image "$OUTPUT_IMAGE" "$IMAGE_SIZE" "$DATA_PARTITION_SIZE" "$ARTEMIS_AB_LAYOUT" "$ARTEMIS_AB_BOOT_LAYOUT"

MOUNT_DIR="$(mktemp -d /tmp/artemis-image.XXXXXX)"
"$SCRIPT_DIR/scripts/mount_image.sh" "$OUTPUT_IMAGE" "$MOUNT_DIR"
# shellcheck disable=SC1090
. "$MOUNT_DIR/.artemis-mount.env"
export ARTEMIS_IMAGE_BOOT_DIR="$BOOT_DIR"
export ARTEMIS_IMAGE_SELECTOR_DIR="${SELECTOR_DIR:-}"
if [ "${ARTEMIS_REQUIRE_DATA_PARTITION:-0}" = "1" ]; then
  [ -n "${DATA_DEV:-}" ] || die "data partition was requested, but no ARTEMIS-DATA partition was found after mounting"
  mountpoint -q "$DATA_DIR" || die "data partition was requested, but $DATA_DIR is not mounted"
fi
if [ "$ARTEMIS_AB_LAYOUT" = "1" ]; then
  [ -n "${ROOT_B_DEV:-}" ] || die "A/B layout was requested, but no ARTEMIS-ROOT-B partition was found after mounting"
  export ARTEMIS_RAUC_ROOTFS_0_DEVICE="/dev/disk/by-partuuid/$(partition_partuuid "$ROOT_DEV")"
  export ARTEMIS_RAUC_ROOTFS_1_DEVICE="/dev/disk/by-partuuid/$(partition_partuuid "$ROOT_B_DEV")"
fi
if [ "$ARTEMIS_AB_BOOT_LAYOUT" = "1" ]; then
  [ -n "${BOOTSEL_DEV:-}" ] || die "full A/B boot layout was requested, but no selector partition was found after mounting"
  [ -n "${BOOT_B_DEV:-}" ] || die "full A/B boot layout was requested, but no ARTEMIS-BOOT-B partition was found after mounting"
  export ARTEMIS_RAUC_BOOTLOADER="${ARTEMIS_RAUC_BOOTLOADER:-custom}"
  export ARTEMIS_RAUC_ACTIVATE_INSTALLED="${ARTEMIS_RAUC_ACTIVATE_INSTALLED:-true}"
  export ARTEMIS_BOOTSEL_DEVICE="/dev/disk/by-partuuid/$(partition_partuuid "$BOOTSEL_DEV")"
  export ARTEMIS_RAUC_BOOTFS_0_DEVICE="/dev/disk/by-partuuid/$(partition_partuuid "$BOOT_DEV")"
  export ARTEMIS_RAUC_BOOTFS_1_DEVICE="/dev/disk/by-partuuid/$(partition_partuuid "$BOOT_B_DEV")"
  export ARTEMIS_ROOTFS_0_PARTUUID="$(partition_partuuid "$ROOT_DEV")"
  export ARTEMIS_ROOTFS_1_PARTUUID="$(partition_partuuid "$ROOT_B_DEV")"
fi

prepare_chroot_runtime "$ROOT_DIR"

"$SCRIPT_DIR/scripts/configure_initramfs.sh" "$ROOT_DIR"
# Set HostKey before apt. The OpenSSH postinst generates default keys if
# sshd -G lists /etc/ssh/ssh_host_* paths, leaving secrets in freed blocks.
install -Dm644 "$SCRIPT_DIR/rootfs/etc/ssh/sshd_config.d/01-artemis-host.conf" \
  "$ROOT_DIR/etc/ssh/sshd_config.d/01-artemis-host.conf"
"$SCRIPT_DIR/scripts/install_packages.sh" "$ROOT_DIR"
if [[ $ARTEMIS_BUILD_PROFILE == sd-production ]]; then
  "$SCRIPT_DIR/scripts/install_sd_app_runtime.sh" "$ROOT_DIR"
fi
"$SCRIPT_DIR/scripts/install_labwc.sh" "$ROOT_DIR"
if [ "$ARTEMIS_AUTO_STORAGE" = 1 ]; then
  export ARTEMIS_FACTORY_DISK="$LOOP_DEV"
  "$SCRIPT_DIR/scripts/configure_storage.sh" "$ROOT_DIR" "$LOOP_DEV"
fi
"$SCRIPT_DIR/scripts/configure_splash.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/install_guitarix.sh" "$ROOT_DIR"
if [ "$ARTEMIS_SURGE_BUILD_FROM_SOURCE" = "1" ] || [ -n "$ARTEMIS_SURGE_PACKAGE" ]; then
  "$SCRIPT_DIR/scripts/install_surge.sh" "$ROOT_DIR"
else
  install -d -m 0755 "$ROOT_DIR/etc/artemis"
  printf 'installed=0\nreason=not-requested\n' > "$ROOT_DIR/etc/artemis/surge.env"
fi
"$SCRIPT_DIR/scripts/configure_boot.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/install_audio_codec.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_user.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/install_artemis.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_data.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_ssh_access.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_kiosk.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_usb_transfer.sh" "$ROOT_DIR"

if [ "$ARTEMIS_SKIP_APP_INIT" = "1" ]; then
  warn "skipping application initialization by request"
else
  "$SCRIPT_DIR/scripts/initialise_apps.sh" "$ROOT_DIR"
fi

# Independent offline repair payload for read-only cards.
launchpad_root="$ROOT_DIR/home/$ARTEMIS_IMAGE_USER/artemis-os/src/launchpad"
if [[ -f "$launchpad_root/ui/dist/index.html" ]]; then
  install -d "$ROOT_DIR/usr/share/artemis" "$ROOT_DIR/usr/share/fonts/opentype/artemis"
  install -m644 "$launchpad_root/ui/src/assets/fonts/CreatoDisplay-Black.otf" "$ROOT_DIR/usr/share/fonts/opentype/artemis/"
  tar -C "$launchpad_root" -czf "$ROOT_DIR/usr/share/artemis/launchpad.tar.gz" ui/dist webkiosk/dismiss_extension
fi
"$SCRIPT_DIR/scripts/configure_readonly_root.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_release_notes.py" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_rauc.sh" "$ROOT_DIR"
"$SCRIPT_DIR/scripts/configure_sd_profile.py" "$ROOT_DIR"
install -Dm755 "$SCRIPT_DIR/rootfs/usr/local/sbin/artemis-source-policy" "$ROOT_DIR/usr/local/sbin/artemis-source-policy"
if [[ $ARTEMIS_BUILD_PROFILE == default ]]; then
  echo standard > "$ROOT_DIR/etc/artemis/build-profile"
  if [[ $ARTEMIS_READONLY_ROOT == 0 ]]; then
    echo "$ARTEMIS_IMAGE_USER" > "$ROOT_DIR/etc/artemis/development-user"
  fi
fi
# Keep shared audio/Wi-Fi dependencies, disable daemon and D-Bus activation.
for unit in bluetooth.service dbus-org.bluez.service hciuart.service bthelper@.service bluetooth.target; do
  ln -sfn /dev/null "$ROOT_DIR/etc/systemd/system/$unit"
done
rm -f "$ROOT_DIR/etc/systemd/system/bluetooth.target.wants/bluetooth.service"
if ! "$SCRIPT_DIR/scripts/assert_no_github_credentials.sh" "$ROOT_DIR"; then
  export ARTEMIS_REMOVE_FAILED_IMAGE=1
  die "client private keys found in image; removing failed output"
fi
"$SCRIPT_DIR/scripts/validate_image.sh" "$ROOT_DIR"

if [ "$QEMU_INSTALLED" = "1" ]; then
  rm -f "$ROOT_DIR/usr/bin/qemu-aarch64-static"
  QEMU_INSTALLED=0
fi

"$SCRIPT_DIR/scripts/unmount_image.sh" "$MOUNT_DIR"
rm -rf "$MOUNT_DIR"
MOUNT_DIR=""

if [[ $ARTEMIS_AB_BOOT_LAYOUT == 1 ]]; then
  log "populating the second factory boot and root slots"
  "$SCRIPT_DIR/scripts/finalise_factory_slots.sh" "$OUTPUT_IMAGE"
fi

BUILD_SUCCEEDED=1
log "Phase 1 image build complete: $OUTPUT_IMAGE"

if [ "$ARTEMIS_BUILD_RAUC_BUNDLE" = "1" ]; then
  "$SCRIPT_DIR/scripts/build_rauc_bundle.sh" "$OUTPUT_IMAGE" "$ARTEMIS_RAUC_BUNDLE_OUTPUT"
  if [ "$ARTEMIS_GENERATE_RELEASE_MANIFEST" = "1" ]; then
    release_manifest_args=(
      --bundle "$ARTEMIS_RAUC_BUNDLE_OUTPUT"
      --output "$ARTEMIS_RELEASE_MANIFEST_OUTPUT"
      --channel "$ARTEMIS_RELEASE_CHANNEL"
      --compatible "${ARTEMIS_RAUC_COMPATIBLE:-artemis-cm5}"
      --version "$ARTEMIS_RAUC_BUNDLE_VERSION"
      --build-id "$ARTEMIS_BUILD_ID"
      --repo-root "$REPO_ROOT"
    )
    if [ -n "$ARTEMIS_RELEASE_BUNDLE_URL" ]; then
      release_manifest_args+=(--bundle-url "$ARTEMIS_RELEASE_BUNDLE_URL")
    fi
    if [ -n "$ARTEMIS_RELEASE_NOTES_URL" ]; then
      release_manifest_args+=(--notes-url "$ARTEMIS_RELEASE_NOTES_URL")
    fi
    "$SCRIPT_DIR/scripts/generate_release_manifest.py" "${release_manifest_args[@]}"
  fi
fi

if [ "$ARTEMIS_BUILD_RAUC_BUNDLE" = "1" ]; then
  log "RAUC bundle complete: $ARTEMIS_RAUC_BUNDLE_OUTPUT"
  if [ "$ARTEMIS_GENERATE_RELEASE_MANIFEST" = "1" ]; then
    log "release manifest complete: $ARTEMIS_RELEASE_MANIFEST_OUTPUT"
  fi
fi
