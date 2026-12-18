# CM5 Lite SD production profile

Select `sd-production` for new CM5 Lite SD images. This is a storage policy,
not a claim of completed hardware qualification or immunity to sudden power loss.
The existing development build remains the default. Use a fresh locked base
image for factory builds. A signed full update can also switch profiles on a
compatible A/B installation without repartitioning the card.

## Build

The Trixie launcher accepts the profile directly:

```bash
artemis-build-trixie --sd-production
# Optional: reuse already staged ARM64 plugin binaries.
artemis-build-trixie --sd-production --use-prebuilt-plugins
```

Its versioned source is `scripts/artemis-build-trixie`. The host launcher runs
the repository build entrypoint inside the installed `/opt/artemis-trixie`
environment. Signing/provisioning variables are preserved through sudo; any
referenced files must be accessible inside that environment. The repository is
bind-mounted, but arbitrary host paths are not.

For a build outside that launcher, the normal application + image pipeline also
accepts `--sd-production` or `ARTEMIS_BUILD_PROFILE=sd-production`. As your normal
build user, run:

```bash
./scripts/build.sh --sd-production
```

This builds `build/output/artemis-cm5-lite-sd-production.img` and its signed
bundle, using the locked application build, 29 GiB image, 8 GiB initial data partition,
and a 4 GiB USB base. Image, bundle and release-manifest stems identify
the selected storage profile:

| Profile | Image | Bundle |
| --- | --- | --- |
| SD production | `artemis-cm5-lite-sd-production.img` | `artemis_os_sd_V1.1.2.raucb` |
| Standard (default) | `artemis-a76-guitarix-rt-kernel-standard.img` | `artemis_os_standard_V1.1.2.raucb` |

Choose the target profile deliberately in **Updates → USB**. The SD bundle
makes the system read-only. The standard bundle makes it writable. See the
[update policy](README.md#112-update-and-radio-policy) for older builds. To run
[Prod To Dev](../DOCS/PROD_TO_DEV.md), keep the production card and flash
the standard image onto separate media. On an existing writable standard
installation, use the standard update. Check that root has at least 3 GiB
free before starting. Extra card capacity goes to data and USB storage.

The matching manifests end in `.release.json`. `standard` means the existing
default storage policy; it does not claim eMMC-only compatibility. Existing
artifacts are not renamed. The copy/download helpers use the same names; select
SD with `ARTEMIS_BUILD_PROFILE=sd-production ./main.sh auto -c` or `./main.sh auto -s`
(with the same environment prefix). `ARTEMIS_BUNDLE_NAME` remains an explicit
filename override for those helpers and the normal build pipeline.

Both profiles use the public certificate in `build/keyring/rauc-dev.cert.pem`
and the private key in `$HOME/.config/artemis/signing/rauc-dev.key.pem` by
default. Set `ARTEMIS_RAUC_KEYRING`, `ARTEMIS_RAUC_CERT` and `ARTEMIS_RAUC_KEY`
for other signing material. The release channel defaults to `development`.
Set `ARTEMIS_RELEASE_CHANNEL` to select another channel. The `dev` account
starts with password login locked unless `ARTEMIS_IMAGE_PASSWORD` is provisioned.

For an existing artifact preparation workflow, the image builder also accepts:

```bash
sudo build/build_image.sh --profile sd-production \
  --input /path/to/locked-pi-os-lite.img \
  --output build/output/artemis-cm5-lite-sd-production.img \
  --image-size 29G --data-size 8G --usb-transfer-size 4G \
  --rauc-keyring build/keyring/rauc-dev.cert.pem \
  --rauc-cert build/keyring/rauc-dev.cert.pem --rauc-key $HOME/.config/artemis/signing/rauc-dev.key.pem \
  --release-channel development
```

Supply the usual prepared application artifacts and provisioning options too.
The direct builder retains its existing credential defaults unless overridden;
`--profile` sets storage policy, not credential policy. Size the image against the
smallest **measured** card capacity in the approved lot, not its printed capacity.
Without an explicit size, the existing full A/B builder default is 19 GiB.

## Policy

| Area | SD production behavior |
| --- | --- |
| Updates | Full A/B: selector, boot A/B, root A/B, shared data; existing RAUC health acceptance and tryboot rollback |
| OS | Read-only root; existing RAM `/tmp` and `/var/tmp`; active boot FAT mounted read-only/noatime |
| Data | Required ext4 mount, `noatime,data=ordered,commit=5,errors=remount-ro`, boot fsck pass 2; retain the journal and default barriers |
| Data dependencies | Remove `nofail` from persistent binds; kiosk and RAUC explicitly require data; unrecoverable data errors require service intervention |
| Login/display sessions | Bind `/var/lib/systemd/linger` to `/data/system/systemd-linger`; create its source before mounting, including when updating an older card by bundle |
| User files / USB | USB mass-storage export enabled; preallocated exFAT transfer image on ext4, with exclusive local/host ownership, flush checks and offline exFAT repair checks |
| Logs | `/var/log` and Houston/Launchpad file-log tree each capped at 32 MiB tmpfs; journal volatile and capped at 16 MiB. Bounded trial-boot snapshots on `/data` survive rollback |
| Swap | RAM-only zram, sized to RAM with a 2 GiB cap; no fstab swap or disk writeback. Keep the generic zram generator and swap target enabled; mask dphys-swapfile and the Raspberry Pi swap generator/writeback |
| Background writes | Mask apt/unattended update units, man-db, periodic trim/scrub, automatic EEPROM update and completed first-boot resize/SSH-marker helpers; update OS via signed A/B releases |
| Crash dumps | Disable systemd-coredump storage/processing |
| Identity/settings | Wi-Fi, legacy pairing data, random seed, browser profiles/localStorage, presets, recordings and RAUC state remain persistent. Normal upgrades clear the retired MIDI receiver opt-in. |

The profile is recorded in `/etc/artemis/build-profile`. Contradictory CLI
options (writable root, single root, no data, no resize) fail
early, independent of option order. Profile requirements override environment
layout defaults. On freshly flashed full images, the pinned initramfs expands
only the data area before mounting root. The read-only root policy and masked
generic root expansion helpers stay in effect. The normal pipeline adds
`ARTEMIS_USB_GROWTH_PERCENT` (default 75) of the extra MiB to USB and keeps
a 512 MiB internal reserve by default. The direct builder defaults to a fixed
2 GiB and accepts `--usb-transfer-size`. See [factory sizing](README.md#factory-storage-sizing).

RAUC updates keep existing data and USB sizes unchanged. Pending and completed
state lives on p7. Capture `/run/artemis-storage.log` and
`journalctl -b -u artemis-storage -u artemis-usb-transfer` before power cycling
because SD logs are volatile. Follow [storage recovery](USB_DATA_TRANSFER.md#factory-provisioning-and-recovery)
if initialization stops.
`--no-usb-transfer` remains an explicit development/debug opt-out.

Use **Recordings → USB transfer** (or the NAM/IR import guide), enable USB, and
copy files from the **ARTEMIS** drive on the computer. Eject that drive on the
computer before choosing **Finish USB transfer** on Artemis. Internal presets,
settings and system state stay on protected ext4 and are not exported.

The helper flushes and unmounts local exFAT, waits for loop-device release, then
flushes the outer ext4 filesystem and checks exFAT before export. Returning to
local mode detaches the gadget and checks exFAT before mounting; boot uses the
same recovery path. Flush errors, busy local files, another loop-device owner,
or an unrepairable volume prevent the handoff. Host write-cache flush requests
remain enabled (`nofua=0`). Existing UI ejection confirmation is retained.

exFAT is not journaled: a cable pull or power cut can still lose in-flight files
or require repair. Flushes cannot recover data still cached on the computer.
The helper never automatically formats a damaged transfer image. See
[USB transfer and recovery](USB_DATA_TRANSFER.md) for the full workflow.

Log limits prevent unbounded RAM use, but a log flood can fill the file-log tmpfs
and cause diagnostic writes to fail. Verify logging rotation and application
behavior in soak tests; export diagnostics before reboot or use a separately
qualified remote logging setup. Persistent browser profiles still cause writes;
do not put them in RAM without first separating required localStorage settings.

The selector is mounted read-only for status queries. Accepting the already
primary slot does not rewrite `autoboot.txt`. Actual selection changes still
write FAT: the existing temp-file/rename protocol is **not** an atomic power-fail
transaction on FAT. A/B does not eliminate this shared point of failure. RAUC
verity verifies update bundles; it does not make the running rootfs dm-verity
protected or repair a failed card.

## Launchpad Packages

The signed root supplies the Flatpak, Java, AppImage and Files prerequisites.
It carries authenticated btop and WayVNC archives without installing a VNC
service. AppMan installs those binaries and builds Files on demand under
`/data/artemis/applications`. Updating those three apps refreshes them from
the running bundle. Other supported apps still need an Internet connection.

AppMan runs the SD install, update and remove helpers as the kiosk user with
privilege escalation disabled. Keep new packages off the data-only list until
all three operations work without changing system packages. Steam requires
a writable standard card. Prod to Dev stays disabled while the SD profile is running.

## Remaining work before release

1. Qualify an industrial/high-endurance card SKU and firmware revision with the
   supplier, including power-fail behavior and temperature/endurance ratings.
   Measure written sectors over real idle, playing, recording, and update loads;
   estimate service life with write amplification and supplier endurance data.
   Set free-space alarms and maintain room for saves, recordings and updates.
   Partitions on one card share the same flash controller and failure domain.
2. Review the CM5 Lite carrier's SD power switch, `SD_PWR_ON`, signal integrity,
   connector retention, and supply transients against the CM5 datasheet. Add
   power-fail detection and enough hold-up energy to flush and shut down under
   worst-case load/card latency. A shutdown button alone does not handle unplugging.
   Qualify a hardware watchdog and EEPROM boot policy on the actual carrier;
   this profile does not enable an untested watchdog or flash EEPROM automatically.
3. Audit every acknowledged save: write a temporary file on the same filesystem,
   flush and `fsync` it, rename, then `fsync` its parent directory before reporting
   success. Some existing writers already fsync files and rename, but this build
   change does not audit or fix all application transactions. Test database
   recovery, multi-file song saves, imports and recording finalization. ext4
   journaling protects filesystem metadata; it does not guarantee the latest
   application save. `commit=5` is not a five-second maximum data-loss guarantee.
4. Test cuts during inactive boot/root writes, trial boot, health acceptance,
   selector updates and data journal replay. Include cuts during host USB writes,
   local recordings and both USB ownership transitions; verify recovery before
   mounting/exporting and compare completed-transfer hashes. Booting a known-good slot is only
   possible if the shared selector/card is intact. Define a service recovery
   procedure for selector damage and unrepairable `/data`; never auto-format
   user data. Keep user backups off the card. Do not assume rollback reverses a
   shared-data schema migration; maintain backward compatibility across slots.

## Target acceptance

Run on both A and B, using the exact production card/carrier/power supply:

```bash
cat /etc/artemis/build-profile
for path in / /boot/firmware /data /var/log; do
  findmnt --mountpoint "$path" -o SOURCE,TARGET,FSTYPE,OPTIONS
done
findmnt -T /data/artemis/houston/data/logs
swapon --show
cat /sys/block/zram0/backing_dev
systemctl --failed
rauc status
journalctl --disk-usage
cat /sys/block/mmcblk0/stat
```

Expect root and boot read-only, data read-write ext4,
logs on tmpfs, and only `/dev/zram0` swap with `backing_dev` reporting `none`.
Confirm no swap writeback loop devices, required data
mounts and persisted Wi-Fi/pairing/presets after reboots. Verify settings and
browser localStorage survive; logs should not. Check all services for writes to
read-only root. Exercise maximum audio/plugin/recording load and RAM exhaustion.

Record a baseline of SD written sectors and repeat over a 24–72 hour soak.
Exercise near-full `/data`, full log tmpfs, SD I/O errors, brownouts, rapid power
cycles and cold boots. Run a randomized power-cut campaign (e.g. at least 1,000
cuts per approved configuration, plus targeted update/selector cuts), compare
saved-content hashes, and inspect filesystem recovery offline. The number is a
starting acceptance target, not a statistical lifetime guarantee. Do not declare
production readiness until loss-of-power and update recovery criteria are met.

Host checks:

```bash
python3 -m unittest discover -s build/tests -p test_build_profiles.py -v
python3 -m unittest discover -s build/tests -p test_sd_profile.py -v
python3 -m unittest discover -s build/tests -p test_boot_debug.py -v
python3 -m unittest discover -s build/tests -p test_readonly_state.py -v
python3 -m unittest discover -s build/tests -p test_usb_transfer.py -v
bash build/tests/test_configure_rauc.sh
bash build/tests/test_build_entrypoint.sh
```

These exercise generated policy, idempotence, regression detection, CLI guards,
boot-selector generation, USB handoff ordering and repair failure handling.
They do not replace building/flashing the complete
image or physical power-cut testing.

## Diagnosing a failed trial

The earlier SD build omitted writable `/var/lib/systemd/linger`, causing
`systemd-logind` to fail with `238/STATE_DIRECTORY` on the read-only root.
Without logind, PAM sessions and the Wayland display session failed and
Launchpad never started. Read-only builds now prepare and bind this directory
before logind starts. A bundle includes the startup migration for existing
`/data`; it does not require reformatting or reflashing the card.

If a trial shows a black screen, SSH is unavailable, and
`/data/rauc/boot-health` contains no report, SD builds now include an early
`artemis-boot-debug.service`. It is installed in the rootfs delivered by the
bundle; no separate script transfer or full-card reflash is needed on an
existing compatible A/B layout.

Capture starts when `/data` mounts, before the multi-user boot-health service,
and saves up to seven bounded snapshots under `/data/rauc/boot-debug/latest/`.
They include the boot ID, failed units, pending jobs, mounts, memory,
the kernel/system journal and application
log tails. Each snapshot is flushed to the shared filesystem. Normal primary
boots do not write diagnostic snapshots, and collection stops once a trial is
accepted. Only the latest trial is retained, so repeated updates do not grow
the diagnostic archive. A selector read failure also enables capture. If boot
fails before `/data` mounts, this tool cannot save a report either.

Allow at least five minutes for the trial and normal health rollback: the
180-second health deadline starts when the service starts, and early boot can
add time. If it remains black, reset to return to the working primary and
inspect the saved logs:

```bash
sudo ls -lt /data/rauc/boot-debug/latest
sudo tail -n 200 /data/rauc/boot-debug/latest/00.log
```

Also inspect the highest numbered `.log` for later startup failures. The
collector does not change boot acceptance or rollback rules. Existing bundles
built before this collector was added do not contain it.

## References

- [Raspberry Pi CM5 datasheet](https://datasheets.raspberrypi.com/cm5/cm5-datasheet.pdf): carrier SD interface and power control.
- [Linux ext4 documentation](https://cdn.kernel.org/doc/html/latest/admin-guide/ext4.html): journaling, commit intervals and delayed-allocation loss semantics.
- [Raspberry Pi swap implementation](https://github.com/raspberrypi/rpi-swap): zram can use SD-backed writeback; checking only the swap device name is insufficient.
