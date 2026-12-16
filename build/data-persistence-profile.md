# Artemis Data Persistence Profile

This is the Phase 1 `/data` persistence profile. The goal is not a read-only
rootfs yet; it is that expected Artemis runtime state survives rootfs updates
and lands under `/data`, `/run`, or `/tmp`.

## Partition Model

Default single-rootfs development images use:

- `p1`: Raspberry Pi firmware boot partition, mounted at `/boot/firmware`.
- `p2`: current rootfs, mounted at `/`.
- `p3`: ext4 filesystem labeled `ARTEMIS-DATA`, mounted at `/data`.

Rootfs-only updateable test images built with `--ab-layout` use:

- `p1`: Raspberry Pi firmware boot partition, mounted at `/boot/firmware`.
- `p2`: rootfs A.
- `p3`: inactive rootfs B, labeled `ARTEMIS-ROOT-B`.
- `p4`: ext4 filesystem labeled `ARTEMIS-DATA`, mounted at `/data`.

The builder adds this fstab entry:

```fstab
LABEL=ARTEMIS-DATA /data ext4 defaults,nofail 0 2
```

Full boot A/B images built with `--ab-boot-layout` use `p1` as the Raspberry Pi
firmware selector, `p2`/`p3` as boot A/B, `p5`/`p6` as rootfs A/B, and `p7` as
the shared `/data` partition.

Acceptance check on a flashed target: `lsblk -f` must show a partition labeled
`ARTEMIS-DATA`, `findmnt` must show `/data`, and
`/usr/local/bin/artemis_profile_persistence` must exist. In `--ab-layout`
images, `ARTEMIS-DATA` is expected to be partition 4; in `--ab-boot-layout`
images it is expected to be partition 7. If those are missing, the target is
still running a legacy two-partition image and the write audit is not measuring
the `/data` migration.

## Artemis App State

The kiosk environment redirects these runtime paths:

- `ARTEMIS_STATE_DIR=/data/artemis/state`
- `XDG_CONFIG_HOME=/data/artemis/config`
- `XDG_CACHE_HOME=/data/artemis/cache`
- `XDG_DATA_HOME=/data/artemis/share`
- `XDG_STATE_HOME=/data/artemis/state`
- `ARTEMIS_LABWC_CONFIG_FILE=/data/artemis/config/labwc/rc.xml`
- `NPM_CONFIG_CACHE=/data/artemis/cache/npm`
- `PIP_CACHE_DIR=/data/artemis/cache/pip`
- `ARTEMIS_HOUSTON_ROOT=/data/artemis/houston`
- `LAUNCHPAD_STATE_DIR=/data/artemis/houston/data/launchpad`
- `LAUNCHPAD_APP_LOG_DIR=/data/artemis/houston/data/logs/launchpad`
- `LAUNCHPAD_CHROMIUM_PROFILE_DIR=/data/artemis/houston/data/launchpad/chromium-profile`
- `ARTEMIS_USER_FILES_ROOT=/data/artemis/user-files`
- `LAUNCHPAD_USER_FILES_ROOT=/data/artemis/user-files`
- `LAUNCHPAD_USER_DOWNLOADS_DIR=/data/artemis/user-files/Downloads`
- `LAUNCHPAD_USER_RECORDINGS_DIR=/data/artemis/user-files/Recordings`
- `LAUNCHPAD_USER_UPDATES_DIR=/data/artemis/user-files/Updates`
- `LAUNCHPAD_USER_IMPORTS_DIR=/data/artemis/user-files/Imports`
- `LAUNCHPAD_BROWSER_DOWNLOAD_ROOT=/data/artemis/user-files`
- `HOUSTON_DATA_DIR=/data/artemis/houston/data`
- `GROOVEBOX_DATA_DIR=/data/artemis/houston/data/groovebox`
- `HOUSTON_RECORDINGS_DIR=/data/artemis/user-files/Recordings`
- `HOUSTON_BACKEND_LOG=/data/artemis/houston/data/logs/houston/backend.log`
- `HOUSTON_AUDIO_LOG_DIR=/data/artemis/houston/data/logs/houston/audio`
- `HOUSTON_UART_LOG_DIR=/data/artemis/houston/data/logs/houston`
- `HOUSTON_PLUGIN_LOG_DIR=/data/artemis/houston/data/logs/houston/plugins`
- `HOUSTON_UI_SERVER_LOG=/data/artemis/houston/data/logs/houston/ui-http.log`
- `HOUSTON_CHROMIUM_PROFILE_DIR=/data/artemis/houston/data/houston-chromium-profile`
- `HOUSTON_LOADING_SCREEN_STATUS_FILE=/data/artemis/houston/data/state/houston/loading_screen_status.json`
- `HOUSTON_LOADING_SCREEN_PID_FILE=/data/artemis/houston/data/run/houston/loading_screen.pid`

Chromium localStorage-backed settings therefore live in the Launchpad/Houston
profile directories under `/data/artemis/houston/data`.

Groovebox libraries, saved kits/songs/scenes and their audio/MIDI assets, settings,
and Chromium profile live below `GROOVEBOX_DATA_DIR`, so Launchpad's existing
Houston archive includes them. Groovebox also discovers this location when run
directly on Artemis. Saved asset references are relative to that directory and
are resolved when recalled. Archive creation and restore exclude Groovebox's
`run` directory to avoid restoring stale process IDs and live telemetry. Recorder
audio must first be saved as a Song/Scene or exported; in-memory takes are not
part of a filesystem archive.

## User Files and USB Ownership

`/data/artemis/user-files` is a local mount of the preallocated exFAT image at
`/data/artemis/usb/transfer.img`. Downloads, recordings, NAM/IR imports, and
offline update bundles live there. The backing file is root-owned mode `0600`;
the exFAT mount maps files to the fixed image-user UID and GID.

With `--no-usb-transfer`, the same allowlisted folder layout remains as normal
directories on `ARTEMIS-DATA`. The Files page still works, but no exFAT backing
image, gadget helper, or host transfer is installed.

The exFAT filesystem has exactly one owner at a time:

- **local mode:** it is loop-mounted at `/data/artemis/user-files`, and Artemis
  applications may use it;
- **USB mode:** the local mount is absent and configfs exposes the backing file
  as a removable USB mass-storage LUN.

The root helper refuses a second local mount, and local unmount fails while an
application has open files. `artemis-usb-transfer.service` restores local mode
before the kiosk starts. `/data/system`, application profiles, logs, and RAUC
state remain on the internal ext4 filesystem and are never presented to the
host.

See [USB_DATA_TRANSFER.md](USB_DATA_TRANSFER.md) for the operator workflow and
unsafe-removal recovery procedure.

## System State Moved To Data

These paths are bind-mounted from `/data/system`:

- `/etc/NetworkManager/system-connections`: Wi-Fi profiles and PSKs.
- `/var/lib/NetworkManager`: NetworkManager runtime/persistent state.
- `/var/lib/bluetooth`: legacy pairing data retained for rollback and cleared on Factory Reset.
- `/var/lib/systemd/rfkill`: remembered Wi-Fi/Bluetooth radio block state.
- `/var/lib/systemd/timesync`: systemd-timesync clock state.
- `/var/lib/alsa`: ALSA mixer state if `alsactl` is used.
- `/var/lib/cloud`: cloud-init instance and datasource state.
- `/var/log`: system and boot logs.
- `/var/lib/systemd/backlight`: display backlight restore state.
- `/var/lib/systemd/timers`: systemd timer stamps.
- `/var/lib/systemd/random-seed`: boot entropy seed.
- `/var/backups`: package/system backup files such as alternatives backups.
- `/data/system/ssh/ssh_host_*`: stable device SSH host identity shared across A/B
  slots.

Interactive operator shell files are also redirected away from the rootfs:

- `/home/lite/.bash_history -> /data/artemis/state/shell/lite/bash_history`
- `/home/lite/.lesshst -> /data/artemis/state/shell/lite/lesshst`
- `/home/lite/.sudo_as_admin_successful -> /data/artemis/state/shell/lite/sudo_as_admin_successful`
- `sudo` lecture marker creation is also disabled with `Defaults lecture=never`.

The builder disables the rootfs-backed `dphys-swapfile` swapfile and removes
`/var/swap`; zram swap can still be used. Resolver updates are routed through
NetworkManager by making `/etc/resolv.conf` a symlink to
`/run/NetworkManager/resolv.conf`. The builder strips Raspberry Pi's first-boot
`resize` cmdline token after partitioning the image and sets
`PYTHONDONTWRITEBYTECODE=1` for the kiosk runtime so normal Houston startup does
not write `__pycache__` files into the rootfs app tree.

The builder also installs RAUC runtime support into every updateable rootfs:
`rauc`, `rauc-service`, `squashfs-tools`, `dmsetup`, `kmod`,
`/etc/rauc/system.conf`, the public `/etc/rauc/keyring.pem`, and
`/etc/modules-load.d/artemis-rauc.conf`.

When `--ab-layout` or `--ab-boot-layout` is used, the builder creates rootfs B
and writes the RAUC slot devices as the generated PARTUUID paths for rootfs A
and rootfs B. The full boot A/B layout also writes bootfs child slots for the
two FAT boot partitions.

## Manual Proof Commands

Before changing storage on a target, record the working baseline:

```bash
lsblk -f
findmnt
cat /boot/firmware/cmdline.txt
cat /etc/fstab
systemctl status artemis-kiosk
```

After exercising Wi-Fi, Houston presets/theme/footswitch settings, Chromium
localStorage-backed settings, logs and audio startup:

```bash
sudo artemis_profile_persistence 30
```

The helper prints mounted persistence paths, a compact summary of recent rootfs
writes, top write buckets, candidate migration buckets, and a bounded list of
example paths. Use `sudo artemis_profile_persistence 30 --all > /tmp/artemis-persistence.txt`
only when a complete raw path list is needed. Anything important outside
`/data`, `/run`, `/tmp`, or expected system files is a migration item before the
read-only-root rehearsal.

## 2026-07-06 Flashed Target Check

The first flashed target run after the builder changes did not boot a `/data`
image:

- `sudo artemis_profile_persistence 30` failed with `command not found`.
- `lsblk -f` showed only `mmcblk0p1` and `mmcblk0p2`; there was no
  `mmcblk0p3` labeled `ARTEMIS-DATA`.
- `findmnt` showed no `/data` mount.
- `/etc/fstab` contained only the stock `proc`, boot, and rootfs entries.

Treat that run as another legacy two-partition baseline, not as a migration
failure. The large write set under `/home/lite/.cache/launchpad`,
`/home/lite/.local/state/artemis`, `/home/lite/artemis-os/src/houston/data`,
`/var/lib/NetworkManager`, `/var/lib/alsa`, and `/var/lib/systemd` is expected
for the old layout and should be rechecked only after the flashed target passes
the `/data` acceptance checks above.

## 2026-07-06 Data Target Check

The next flashed target did boot the new filesystem model:

- `lsblk -f` showed `mmcblk0p3` as ext4 labeled `ARTEMIS-DATA`.
- `findmnt` showed `/data` mounted from `mmcblk0p3`.
- `findmnt` showed the expected bind mounts for NetworkManager
  connections/state, Bluetooth, ALSA, rfkill, and timesync.
- `artemis-kiosk.service` was enabled and running.

One builder bug was found: `/etc/fstab` was rewritten through `mktemp`, which
left it mode `0600`; non-root `cat /etc/fstab` failed with `Permission denied`.
The builder now restores `/etc/fstab` to root-owned mode `0644`, and validation
checks that permission.

## 2026-07-06 First Data Write Audit

The first raw write capture from the `/data` target had 17,269 paths. The large
majority were first-image build/app-init artifacts, not ongoing runtime state:

- 16,831 paths under `/home/lite/artemis-os/src`, mostly venv and UI
  dependency/build outputs created by image initialization.
- 339 paths under `/home/lite/.npm` and 67 under `/home/lite/.cache/pip`,
  caused by npm/pip caches during app initialization.

The builder now prepares the two static UI `dist/` trees on the host and copies
only those artifacts into the image, so the normal path does not create UI
`node_modules` in the rootfs at all. Apt archives, npm content, completed UI
artifacts, and pip downloads use dedicated host-only subdirectory bind mounts
under `build/cache/` while the image is assembled. Those mounts are removed
before the image is finalized, and their contents are never copied into `/data`
or the rootfs. When host UI building
is unavailable, the compatibility fallback uses the same host cache when it is
enabled, or a temporary in-image cache that is removed before validation.

The remaining meaningful rootfs writes were small and system-level:

- `/var/lib/cloud`
- `/var/log`
- `/var/lib/systemd/timers`
- `/var/lib/systemd/backlight`
- `/var/lib/systemd/random-seed`
- `/var/backups`
- operator shell traces such as `/home/lite/.sudo_as_admin_successful` and
  `/home/lite/.lesshst`

Cloud-init, logs, systemd timer/backlight/random-seed state, and backups are now
bind-mounted from `/data/system`. `/etc/resolv.conf` remains an audit item; the
likely final shape is a volatile resolver file under `/run` once the network
manager policy is fixed for read-only root.

## 2026-07-06 Expanded Data Write Audit

After adding the cloud-init, log, systemd state, and backup binds, the target
showed all expected `/data/system` mounts. A 30-minute profile still included
recent image/app-init mtimes under `/home/lite/artemis-os/src`, but the
10-minute filtered runtime check reduced to:

- `/home/lite/.sudo_as_admin_successful`

This is operator shell/sudo state, not kiosk runtime state. The builder now
redirects shell history and the sudo marker to `/data`, disables sudo lecture
markers, disables the rootfs swapfile, and moves resolver updates to `/run`.

## 2026-07-06 Live Remount Attempt

An online `sudo mount -o remount,ro /` attempt on the expanded `/data` target
failed with `mount point is busy`; `findmnt` confirmed `/` stayed `rw,noatime`.
`swapon --show` only reported zram, so the failure was not the old `/var/swap`
file. After `unset HISTFILE`, the 5-minute persistence profile reported zero
rootfs writes.

Treat this as a live-remount limitation, not a persistence failure. The next
meaningful proof is a boot-time read-only-root rehearsal with the production
`--read-only-root` build option, because booting with root read-only avoids
existing processes holding writable rootfs handles.

## 2026-07-06 Manual A/B B-Slot Boot

The writable `/data` target was extended manually with a fourth ext4 partition
for `rootfs-b`. The cloned B slot booted successfully:

- `/proc/cmdline` contained `root=PARTUUID=a5964a68-04` and
  `rauc.slot=rootfs.1`.
- `findmnt` showed `/` mounted from `/dev/mmcblk0p4` as `rw,noatime`.
- `/data` remained mounted from `/dev/mmcblk0p3`.
- All expected `/data/system` bind mounts appeared on the B root.

The 5-minute profile showed `/etc/fstab`, `/etc/resolv.conf`, `/var/swap`, and
`/var/lib/systemd/random-seed`. Treat `/etc/fstab` as the manual slot-neutral
edit and `/var/lib/systemd/random-seed` as data-backed via the file bind mount.
The remaining rootfs-backed readiness items, `/etc/resolv.conf` and
`/var/swap`, are handled by the image builder's read-only-root readiness step.

## 2026-07-06 Manual RAUC Bundle Build

RAUC was installed on the A slot with `rauc-service`; `rauc status` detected the
booted slot from `rauc.slot=rootfs.0`. The expected `bootloader=noop` warnings
appeared because noop cannot report primary/good/bad boot state.

The first manual bundle was built on the host from the production image rootfs
using local development signing material under `build/keyring`. For RAUC 1.11 on
the host, bundle verification uses the global `--keyring` option before the
`info` subcommand:

```bash
rauc bundle --cert=build/keyring/rauc-dev.cert.pem \
  --key=$HOME/.config/artemis/signing/rauc-dev.key.pem \
  build/rauc-manual-001/content \
  build/rauc-manual-001/artemis-manual-001.raucb

rauc --keyring=build/keyring/rauc-dev.cert.pem info \
  build/rauc-manual-001/artemis-manual-001.raucb
```

The resulting bundle verifies as `manual-001`, signed by
`CN = Trinity Labs Artemis RAUC Development`. The image inside is still a large
ext4 artifact, so use HTTP install from the host for this manual proof rather
than copying it into the 2G `/data` partition. The rootfs fstab was made
slot-neutral with `/dev/root` for `/` and `LABEL=bootfs` for `/boot/firmware`;
this avoids carrying the source image's boot partition PARTUUID into the target
A/B card.

RAUC streamed HTTP installs require byte-range support. Python's stock
`http.server` does not provide the range responses RAUC needs, so serve manual
test bundles with `build/scripts/serve_rauc_bundle.py` or another HTTP server
that returns `206 Partial Content` for `Range` requests.

On the target, the first streamed verity install passed signature and manifest
checks, then failed while mounting the bundle because `/dev/mapper/control` was
missing. Verity bundles use the kernel device-mapper verity target during
installation, and streamed installs also need NBD support. For manual target
bring-up, load and persist these modules before retrying the install:
`dm_mod`, `dm_verity`, `nbd`, `loop`, and `squashfs`.

## 2026-07-07 Manual RAUC Install To B

After loading the required target modules, the streamed RAUC install succeeded.
RAUC wrote the inactive B slot and reported `rootfs.1` status `ok` with bundle
version `manual-001`. Manual boot selection then booted B successfully:

- `/etc/artemis-rootfs-version` contained `manual-rauc-001`.
- `/proc/cmdline` contained `root=PARTUUID=a5964a68-04` and
  `rauc.slot=rootfs.1`.
- `findmnt` showed `/` mounted from `/dev/mmcblk0p4`.
- `findmnt /data` showed `/data` still mounted from `/dev/mmcblk0p3`.
- Houston presets created on the previous slot were still present.

This proves the core update model: RAUC can stream a signed verity bundle, write
the inactive rootfs, boot the updated slot manually, and preserve app state via
`/data`.

One new persistence finding appeared during the B boot: SSH host keys differed
between slots, causing the host's `known_hosts` warning. The current SSH preparation service generates host keys on the device. Both slots read them from `/data/system/ssh`.

## Remaining Audit Candidates

These are not moved by the Phase 1 builder yet, but should be considered before
declaring the rootfs read-only:

- `/etc/machine-id`: device identity; keep stable across cloned/A-B roots if
  the deployment flow regenerates it.
- `/var/log/journal`: now covered by the `/var/log` bind if persistent journald
  is enabled.
- `/etc/adjtime`: timekeeping state on systems without a reliable RTC.
- Package-manager state under `/var/lib/dpkg`, `/var/cache/apt`, and
  `/var/lib/apt`: should not be written during normal kiosk runtime; avoid
  package installs during read-only-root operation.
- Browser downloads or imported model files: route user-created content into
  `/data/artemis/user-files`; the Launchpad importer then atomically moves NAM
  and IR assets into the protected Houston libraries.



working baseline before changes:
lite@artemis:~ $ lsblk -f
findmnt
cat /boot/firmware/cmdline.txt
cat /etc/fstab
systemctl status artemis-kiosk
NAME         FSTYPE FSVER LABEL  UUID                                 FSAVAIL FSUSE% MOUNTPOINTS
loop0        swap   1                                                                
mmcblk0                                                                              
├─mmcblk0p1  vfat   FAT32 bootfs B2F0-82D2                             429.6M    15% /boot/firmware
└─mmcblk0p2  ext4   1.0   rootfs 15f4c6be-1102-4331-9904-f78e78afd1fd   20.6G    22% /
mmcblk0boot0                                                                         
mmcblk0boot1                                                                         
zram0        swap   1     zram0  04823bfc-c100-42ce-960d-c8d3ac050a90                [SWAP]
TARGET                                             SOURCE         FSTYPE      OPTIONS
/                                                  /dev/mmcblk0p2 ext4        rw,noatime
├─/sys                                             sysfs          sysfs       rw,nosuid,nodev,noexec,relatime
│ ├─/sys/kernel/security                           securityfs     securityfs  rw,nosuid,nodev,noexec,relatime
│ ├─/sys/fs/cgroup                                 cgroup2        cgroup2     rw,nosuid,nodev,noexec,relatime,nsdelegate,memory_recursiveprot
│ ├─/sys/fs/pstore                                 none           pstore      rw,nosuid,nodev,noexec,relatime
│ ├─/sys/fs/bpf                                    bpf            bpf         rw,nosuid,nodev,noexec,relatime,mode=700
│ ├─/sys/kernel/tracing                            tracefs        tracefs     rw,nosuid,nodev,noexec,relatime
│ ├─/sys/kernel/debug                              debugfs        debugfs     rw,nosuid,nodev,noexec,relatime
│ ├─/sys/fs/fuse/connections                       fusectl        fusectl     rw,nosuid,nodev,noexec,relatime
│ └─/sys/kernel/config                             configfs       configfs    rw,nosuid,nodev,noexec,relatime
├─/proc                                            proc           proc        rw,relatime
│ └─/proc/sys/fs/binfmt_misc                       systemd-1      autofs      rw,relatime,fd=37,pgrp=1,timeout=0,minproto=5,maxproto=5,direct,pipe_ino=2371
│   └─/proc/sys/fs/binfmt_misc                     binfmt_misc    binfmt_misc rw,nosuid,nodev,noexec,relatime
├─/dev                                             udev           devtmpfs    rw,nosuid,relatime,size=987344k,nr_inodes=61709,mode=755
│ ├─/dev/pts                                       devpts         devpts      rw,nosuid,noexec,relatime,gid=5,mode=600,ptmxmode=000
│ ├─/dev/shm                                       tmpfs          tmpfs       rw,nosuid,nodev
│ └─/dev/mqueue                                    mqueue         mqueue      rw,nosuid,nodev,noexec,relatime
├─/run                                             tmpfs          tmpfs       rw,nosuid,nodev,noexec,relatime,size=411696k,mode=755
│ ├─/run/lock                                      tmpfs          tmpfs       rw,nosuid,nodev,noexec,relatime,size=5120k
│ ├─/run/credentials/systemd-journald.service      tmpfs          tmpfs       ro,nosuid,nodev,noexec,relatime,nosymfollow,size=1024k,nr_inodes=1024,mode=700,noswap
│ ├─/run/user/1001                                 tmpfs          tmpfs       rw,nosuid,nodev,relatime,size=205840k,nr_inodes=51460,mode=700,uid=1001,gid=1001
│ └─/run/credentials/serial-getty@ttyAMA10.service tmpfs          tmpfs       ro,nosuid,nodev,noexec,relatime,nosymfollow,size=1024k,nr_inodes=1024,mode=700,noswap
├─/tmp                                             tmpfs          tmpfs       rw,nosuid,nodev,size=1029216k,nr_inodes=1048576
└─/boot/firmware                                   /dev/mmcblk0p1 vfat        rw,relatime,fmask=0022,dmask=0022,codepage=437,iocharset=ascii,shortname=mixed,errors=remount-ro
root=PARTUUID=f1ddea6e-02 rootfstype=ext4 fsck.repair=yes rootwait
proc            /proc           proc    defaults          0       0
PARTUUID=f1ddea6e-01  /boot/firmware  vfat    defaults          0       2
PARTUUID=f1ddea6e-02  /               ext4    defaults,noatime  0       1
● artemis-kiosk.service - Artemis Wayland kiosk
     Loaded: loaded (/etc/systemd/system/artemis-kiosk.service; enabled; preset: enabled)
    Drop-In: /etc/systemd/system/artemis-kiosk.service.d
             └─override.conf
     Active: active (running) since Thu 2026-06-18 01:38:11 BST; 2 weeks 4 days ago
 Invocation: 0322713620834c4abc24d2b2b1bbca0b
    Process: 900 ExecStartPre=/usr/bin/install -d -m 0700 -o lite -g lite /run/user/0 (code=exited, status=0/SUCCESS)
   Main PID: 903 (dbus-run-sessio)
      Tasks: 0 (limit: 2363)
        CPU: 21ms
     CGroup: /system.slice/artemis-kiosk.service
             ‣ 903 /usr/bin/dbus-run-session -- /usr/bin/labwc
