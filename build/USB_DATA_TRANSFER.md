# Artemis USB Data Transfer

Artemis exposes a dedicated user-files volume over the CM5 USB 2.0 OTG port.
It does **not** expose the raw `ARTEMIS-DATA` partition. `/data` contains live
system and application state, including network credentials, Bluetooth state,
logs, SSH host keys, Chromium profiles, and RAUC state. Sharing that filesystem
with a host while Linux is using it would risk corruption and device failure.

The host instead sees a preallocated exFAT filesystem stored at:

```text
/data/artemis/usb/transfer.img
```

Artemis mounts it locally at `/data/artemis/user-files` with these user-visible
folders:

```text
Downloads/
Recordings/
Imports/NAM/
Imports/IR/
Imports/Samples/
Updates/
```

exFAT is used so current Linux, Windows, and macOS hosts can read and write the
volume and so RAUC bundles larger than FAT32's 4 GiB per-file limit can be
copied to `Updates/`.

## CM5 Boot Configuration

The image builder adds the following entry to the `[cm5]` section of
`/boot/firmware/config.txt` through `build/config/artemis-config.txt`:

```ini
[cm5]
dtoverlay=dwc2,dr_mode=peripheral
```

This enables the CM5's USB 2.0 controller in peripheral mode. The image also
loads `dwc2`, `libcomposite`, and `usb_f_mass_storage`. The gadget itself is
created on demand with configfs; it is not permanently enabled from the kernel
command line.

Some Raspberry Pi OS CM5 base images enable DWC2 in host mode. During every
build, `configure_boot.sh` removes active inherited `dtoverlay=dwc2...` entries
before adding the Artemis peripheral entry. `validate_image.sh` then rejects
the image if an active `dr_mode=host` entry remains. Do not restore host mode
alongside the Artemis peripheral overlay; the controller cannot safely use both
roles at once.

The carrier board must route the CM5 USB 2.0 data pair to the intended OTG
connector and provide the correct device-role wiring. Confirm this against the
carrier schematic before target testing.

Hardware and kernel references:

- [Raspberry Pi Compute Module 5 datasheet](https://datasheets.raspberrypi.com/cm5/cm5-datasheet.pdf)
- [Linux USB mass-storage gadget documentation](https://docs.kernel.org/usb/mass-storage.html)
- The target image's `/boot/firmware/overlays/README` entry for `dwc2`

## Build Options

The direct builder enables USB transfer with a fixed 2 GiB backing image by default. The default
`ARTEMIS-DATA` partition is 4 GiB, and the builder reserves at least another
512 MiB for internal state before allocating the backing file.

```bash
sudo ./build/build_image.sh \
  --input build/base-image/raspios-lite-arm64.img \
  --output build/output/artemis.img \
  --usb-transfer-size 2G
```

For a larger transfer volume, increase both `/data` and the transfer size:

```bash
sudo ./build/build_image.sh \
  --input build/base-image/raspios-lite-arm64.img \
  --output build/output/artemis.img \
  --image-size 16G \
  --data-size 8G \
  --usb-transfer-size 4G
```

The `sd-production` profile also keeps USB transfer enabled. Its normal
`scripts/build.sh` pipeline uses a 4 GiB base within the initial 8 GiB data partition;
the direct image builder retains the 2 GiB default and accepts an explicit
`--usb-transfer-size`. SD hardening keeps internal presets/settings on ext4 and
does not remove the computer-facing exFAT volume.

Disable the USB gadget for a legacy/debug image with `--no-usb-transfer`.
The Recordings library and its local `/data/artemis/user-files` directories
remain available, but no exFAT image, USB gadget, helper, or host transfer is
installed.

The equivalent environment variable is `ARTEMIS_USB_TRANSFER_SIZE`; set it to
`0` to disable the feature. The
builder fails rather than overcommitting `/data` when the requested image plus
the internal-state reserve does not fit.

## Factory Provisioning and Recovery

Normal standard and SD production images ship with empty protected USB and
local mount directories. Only the image builder creates a pending
`/data/.artemis-storage/state.json`. Both boot stages skip legacy installations
without that directory. A normal bundle install or rollback preserves existing
sizes, even on a larger card or with a different build percentage.

After ext4 growth, add `floor(extra_MiB * ARTEMIS_USB_GROWTH_PERCENT / 100)`
MiB to the base. The default is 75. Zero retains the base. The service caps
this against available space minus `ARTEMIS_USB_TRANSFER_RESERVE_BYTES`
(default 536870912), rounded down to whole MiB. It records any cap and fails
if the base and reserve cannot fit. With USB disabled no backing file is made.

Under the normal USB ownership lock the service records the target and private
staging inode, preallocates the file, creates exFAT and the user folders, then
unmounts and checks capacity, serial, allocation and the reserve. Publication
uses a hard link that cannot overwrite an existing file. Synced state updates
allow retries after allocation, verification or publication. A completed
installation never reinitializes a missing or damaged file. The normal USB
service checks exFAT, verifies the loop mount and prepares user directories.

The initramfs carries a builder timestamp from after the factory data mount.
On an unset or slow clock, only the offline check and resize processes use
this time. A valid later clock passes through. If the check time still
predates the last mount, growth stops before editing the partition table.
The device clock and the persistent factory policy are unchanged.

If **Artemis Storage Setup Failed** appears, photograph the stage and exit
codes. The full tool output is in RAM only. For a durable diagnostic trace
on a test card, append `artemis.storage_log=usb` to the single command line in
`cmdline.rootfs.0.txt` and `cmdline.rootfs.1.txt` on both boot slots.
Connect a separate removable USB stick with one FAT32 partition labelled
`ARTEMISLOG` before power-on. Each completed early check or handled failure
writes a new `boot-*` file if the stick is available. It contains only
stage, clock, size and result information. No full command line, raw tool
output or user files are exported. Remove the flag after testing. A cut
during the check can prevent the trace from being written.

On an ARM64 builder, run `build/tests/storage_early_clock.sh` with the
unpacked initramfs directory and a regular-file copy of the factory p7.
It runs the packaged filesystem tools on a temporary copy at epoch + 9 s.

Inspect `/run/artemis-storage.log`, `journalctl -b -u artemis-storage -u artemis-usb-transfer`
and the phase on p7. Disconnect conflicting storage and retry a normal boot
after resolving a busy owner or stale partition view.

The initramfs skips mounting p7 when ext4 fills the final partition at the
aligned device end or the factory data UUID differs (typical after an update).
The normal /data filesystem check (fstab pass 2) handles recovery. Inspect
`journalctl -b -u 'systemd-fsck@*' -u data.mount` for those boots.
If growth may still be needed, the initramfs verifies the factory layout
and runs offline `e2fsck -fp` before mounting read-only to inspect the record.
Only exits 0 and 1 allow that mount. Never suppress journal replay on this
probe. The mounted service rechecks the layout and size before resuming any
incomplete USB transaction. See [recovery tests](tests/STORAGE_RECOVERY.md).

A torn sector, unreadable record, failed filesystem check or changed identity
requires service inspection. Preserve a whole-card
copy before offline repair. Verify the DOS chain and UUIDs against the factory
layout, recover data on a copy, and restore from backup if needed. Never
delete the record, recreate the partition table, format a final image or
reflash a populated card as a retry. Sector writes can be damaged by power loss.

## On-device Workflow

Normal boot leaves the exFAT filesystem mounted locally. Launchpad and Houston
may access the user folders only in this state.

1. Return to Launchpad and stop any active recording or download.
2. Open the **NAM** or **IR** import guide, or **Recordings → USB transfer**.
3. Follow the preparation card and tap **Enable USB**.
4. Artemis syncs and unmounts the local exFAT filesystem, then attaches the
   backing image as a removable USB mass-storage LUN.
5. Open the `ARTEMIS` drive on the connected host. Copy unpacked NAM captures
   into `Imports/NAM`, IR WAVs into `Imports/IR`, or audio samples into `Imports`
   outside those folders. Export complete loop folders from `Recordings`.
6. Eject the `ARTEMIS` volume using the host operating system.
7. Acknowledge host ejection in the guide, then tap **Finish USB transfer**.
8. Artemis disconnects the gadget, checks the exFAT filesystem, and mounts it
   locally before file access is restored. The guide shows completion only after
   the helper confirms a local mount. Open Houston to finish asset importing.

Never mount the transfer image locally while it is attached to the USB LUN.
The root helper enforces that exclusion. The kiosk is ordered after
`artemis-usb-transfer.service`, which restores local mode on every boot.

## Guided Update Workflow

Launchpad's **Updates → USB** guide first lists saved update bundles. Select old
bundles and confirm deletion to free space, or continue to keep them. Only the
selected `.raucb` files are removed; the installed system is unaffected.

Enable USB in the Connect step, then copy the new bundle into `ARTEMIS/Updates`.
Eject the drive on the computer and acknowledge ejection before finishing USB.
Only after the helper confirms a local mount does the wizard offer bundle
selection and explicit installation. Existing RAUC validation, progress, retry,
restart and required firmware completion remain authoritative. The **Wi-Fi**
update tab offers the same cleanup and installation stages, with a manifest check
and a streamed, checksum-verified download replacing the USB transfer. Download
progress comes from bytes received versus the manifest size. While downloading,
the volume remains local and USB export is blocked.
Update detection compares the manifest's `build_id` with the ID embedded in the
running image's `/usr/share/artemis/release-notes.json`, independent of the release
name. Missing manifest IDs fail the check; older images without an embedded ID
can still install the published release.

## Administrative Commands

Launchpad uses a narrow sudo policy for these fixed operations:

```bash
sudo -n /usr/local/sbin/artemis-usb-transfer status
sudo -n /usr/local/sbin/artemis-usb-transfer enable
sudo -n /usr/local/sbin/artemis-usb-transfer disable
sudo -n /usr/local/sbin/artemis-usb-transfer install-update \
  /data/artemis/user-files/Updates/artemis-release.raucb
sudo -n /usr/local/sbin/artemis-usb-transfer update-status
sudo -n /usr/local/sbin/artemis-usb-transfer storage-status
sudo -n /usr/local/sbin/artemis-usb-transfer reboot
```

`status` emits stable `key=value` fields including `installed`, `mode`,
`local_mounted`, and `host_connected`. `install-update` accepts only an
absolute canonical path to a regular, non-symlink `.raucb` file beneath the
fixed `Updates` directory. RAUC still verifies bundle compatibility and its
signature before installation.

Launchpad starts this installation in the background and keeps its update panel
visible while navigating the kiosk. It reads the RAUC system D-Bus `Progress`
tuple (`percentage`, `message`, and nesting depth) through `update-status`, so
the displayed percentage is reported by RAUC rather than estimated. While RAUC
has not published progress yet, Launchpad shows an indeterminate state.

On every Launchpad start, the restricted `rauc-slot-status` action reads RAUC's
machine-readable A/B status. If the booted rootfs is good and the other rootfs
is marked bad, Launchpad shows a recovery popup and a persistent notice in
**Updates**. This covers power loss or another interruption during an
update: the incomplete slot remains inactive and the known-good system remains
booted.

After a successful update, RAUC records the installed bundle version on the
new rootfs slot. On direct Houston boot, Launchpad checks the trial slot and
matches this version to the image-embedded `/usr/share/artemis/release-notes.json`.
Houston opens the paged announcement after the splash while audio starts.
When booting into Launchpad, the announcement follows the boot health check.
The foreground app claims the announcement once per build and boot. Tap **Done**
to close it. A plain image flash has no RAUC installation record.

The Storage view uses `storage-status` to obtain root-calculated byte
totals for the transfer drive, logs, applications, system state, and settings.
It receives only aggregate sizes; Launchpad is never granted permission to list
or read protected `/data/system` or transfer-image paths.

After RAUC reports a failed installation, Launchpad keeps the RAUC details
visible and offers a reattempt of the same verified bundle. After a successful
installation, it offers **Restart into update**. This calls the fixed `reboot`
helper only after the in-memory update job has reached its verified success
state; ordinary Files requests cannot use it.

## Unsafe Removal and Recovery

If the host cable is unplugged without ejecting the volume, do not reconnect it
to another host immediately. Disable USB transfer on Artemis. The helper
disconnects the gadget, flushes the backing filesystem and runs `fsck.exfat -p`
before attempting the local mount. Boot uses this same recovery path. Repair
only runs with the gadget detached and no local mount/loop-device owner. If
repair fails, local mounting and subsequent USB export are refused; no automatic
formatting takes place. Internal ext4 state remains separate from exFAT damage,
although both filesystems still share the SD card and its failure modes.

Before export, the helper flushes local user files, unmounts exFAT, waits for the
loop device to release the backing file, flushes the outer ext4 filesystem and
checks exFAT. A busy mount, failed flush or failed filesystem check prevents USB
handoff. The gadget continues to honor host flush requests (`nofua=0`). This
cannot protect writes still cached on the computer: always eject **ARTEMIS** on
the host before selecting **Finish USB transfer**. Power cuts during writing
can still lose files even with these protections.

For target-side diagnosis:

```bash
sudo /usr/local/sbin/artemis-usb-transfer status
findmnt /data/artemis/user-files
sudo losetup -j /data/artemis/usb/transfer.img
sudo systemctl status artemis-usb-transfer.service
ls /sys/class/udc
sudo journalctl -u artemis-usb-transfer.service -b
```

If no UDC appears, confirm `dtoverlay=dwc2,dr_mode=peripheral`, reboot, and
check the carrier's USB role wiring. If local remount fails, keep the backing
image unexported and run `fsck.exfat` under service guidance; do not mount it on
both sides to recover files.

## USB Vendor and Product IDs

Development images default to `0x1d6b:0x0104`, values commonly used by Linux
USB gadget examples. They are not a Trinity Labs production allocation. Before
shipping devices, obtain or license a valid USB vendor/product ID pair and set
`ARTEMIS_USB_VENDOR_ID` and `ARTEMIS_USB_PRODUCT_ID` while building the image.
Do not release a product using another organisation's VID without permission.

## Acceptance Checks

Test at least Linux, Windows, and macOS hosts, including:

- enable, copy, host eject, and disable;
- a busy local file preventing enable;
- a recording or partial browser download preventing safe handoff;
- unplug without eject followed by filesystem repair;
- reboot while local and while a cable is attached;
- files larger than 4 GiB when the backing image is large enough;
- a valid signed RAUC bundle, a corrupt bundle, and a bundle signed by an
  untrusted certificate; and
- repeated local/USB transitions without loop-device leaks.

## Sample Pads

Copy mono or stereo PCM WAV files (8–192 kHz, up to 60 seconds and 32 MiB each) to
`Imports/Samples`. Eject ARTEMIS, finish USB transfer and open **Files → Tracks → Library → Samples**.
Tap **Import Samples** to copy them into the persistent Groovebox library.
The USB originals remain available. A different recording with the same name receives a number.
Retrying an identical copy reuses the saved file. Open **Sample Pads → Edit Kit** in Houston,
then select a pad and step through the samples. The first assignment saves **My Kit**.
Missing sounds stay silent until you reassign them. Back up the library with your Houston archive.
