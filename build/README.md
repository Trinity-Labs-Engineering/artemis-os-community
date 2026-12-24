# Artemis Phase 1 Image Build

For CM5 Lite SD production builds, use the [SD production profile](SD_PRODUCTION.md)
(`artemis-build-trixie --sd-production`, `scripts/build.sh --sd-production`, or
`--profile sd-production` with the direct image builder). The default
`artemis-build-trixie` build writes `build/output/artemis_os_standard_V1.1.2.raucb`.

For a first build, follow [Owner Builds and Private Development](#owner-builds-and-private-development). An installed builder, the base image and your own signing material are required.

This directory automates the known-good Raspberry Pi OS Lite manual bring-up
for Artemis images.

The standard and SD pipelines both use A/B slots and persistent `/data`.
Standard has a writable root and supports [Prod To Dev](../DOCS/PROD_TO_DEV.md).
SD production has a read-only root. Both profiles keep NetworkManager and
mask Bluetooth activation services. The direct image builder also supports
single-root development fixtures.

## Host Requirements

Run this on a Linux host with:

- loop-device and ext4 support
- `parted`
- `e2fsprogs`
- `util-linux` and `coreutils`
- `rsync`
- `dosfstools`
- kernel exFAT support (`exfatprogs` is useful for host-side recovery)
- `rauc` and `squashfs-tools` for signed bundle creation
- `dpkg` (provides `dpkg-deb`) when building or installing a Surge XT package
- `qemu-aarch64-static` and aarch64 binfmt when the host is not ARM64
- `cmake`, `ninja`, the `aarch64-linux-gnu` C/C++ toolchain, and a synced
  Raspberry Pi ARM64 sysroot (default `/opt/pi-sysroot`) for recorder8 and
  sequencer8 cross builds

When the image builder is launched with `sudo`, host-side npm commands run as
the original `SUDO_USER`, not as root. Direct root/CI invocations can set
`ARTEMIS_HOST_ASSET_USER` to a non-root local account with access to the
checkout and build cache; without one, `auto` mode reuses valid cache hits but
falls back to the chroot rather than running npm lifecycle scripts as root.

On Debian/Ubuntu-style hosts the required host packages are typically:

```bash
sudo apt install -y parted e2fsprogs util-linux coreutils rsync dosfstools exfatprogs rauc squashfs-tools qemu-user-static binfmt-support
```

For an Arch host using the legacy RAUC 1.11.3 toolchain, build it from source.

```bash
sudo pacman -S glib2-devel openssl curl dbus json-glib meson ninja
git clone https://github.com/rauc/rauc
cd rauc
git checkout v1.11.3
meson setup build
meson compile -C build
sudo meson install -C build
```

Once this has built from source, remove it from the tree and finish init

```bash
# sudo rm -rf rauc
sudo pacman -S --needed parted e2fsprogs util-linux coreutils rsync dosfstools exfatprogs squashfs-tools qemu-user glib2-devel dpkg
yay -S rauc
sudo systemctl start systemd-binfmt.service
```

For x86_64 Arch hosts building ARM64 images, make sure `qemu-aarch64-static`
is actually present in `PATH`. Depending on your setup that may come from an
additional `qemu-user-static` package or AUR helper package rather than the
base `qemu-user` install alone.

## Basic Usage

Image-build compilation defaults to eight parallel jobs. Override individual
stages with `ARTEMIS_GUITARIX_BUILD_JOBS`, `ARTEMIS_SURGE_BUILD_JOBS`,
`ARTEMIS_GROOVEBOX_BUILD_JOBS`, or
`ARTEMIS_LABWC_BUILD_JOBS`; JUCE services use `JOBS`.

Start from an uncompressed Raspberry Pi OS Lite 64-bit image:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-phase1.img
```

`./main.sh auto -b` is the locked release-development entry
point. Before using `sudo`, it verifies the exact outer gitlinks, checked-out
Houston/Firmware/Launchpad/Groovebox/BT-MIDI/JUCE/OpenMIDI/on-screen-keyboard commits, nested
audio submodules, the package-only Guitarix gitlink, the Guitarix performance
patch, the SurgeXT source revision, and the critical audio build profile in
`build/config/source-lock.env`. Run `scripts/bootstrap.sh` after a
fresh clone or pull; it checks out committed gitlinks rather than following
moving branch tips.

The retired wireless receiver and its installer are excluded, including stale workspace copies. The OpenMIDI catalogue
at `src/midi-library` remains part of the image because Houston reads its data
at runtime.

On a checkout where `./main.sh plugin` has already produced and staged verified
ARM64 binaries for every JUCE target, use:

```bash
./main.sh auto -b --use-prebuilt-plugins
```

This validates and packages the existing tuner, meter, recorder, sequencer and
Spectrum executables. Houston reads dynamics meters directly from Guitarix.
Plain `./main.sh auto -b` retains the normal clean rebuild behavior.

After pulling the plugin removal on an existing build server, run
`./PURGE_T3K.sh` from the checkout. This deletes the old plugin worktree
(including ignored files and downloaded dependencies), its local Git storage,
and plugin-specific build outputs. Save any private work there first.

Houston includes the Trinity TONE3000 publishable client ID. Leave
`TONE3000_PUBLISHABLE_KEY` unset for official builds. A custom build may set it
to its own publishable ID. Existing custom sessions retain their own ID.
The former built-in ID is ignored during provisioning. Players upgrading from
it reconnect once in **Houston → Settings → TONE3000**. Never provision a
client secret or a player token.

JUCE is source-built, not installed globally. `./main.sh auto -b` checks the pinned
JUCE 7.0.12 `src/juce` checkout and initialises that submodule automatically
when it is absent. The same lifecycle is available on macOS through
`scripts/bootstrap.sh`, or JUCE alone can be prepared with
`build/scripts/ensure_juce.sh`. After installing Xcode Command Line Tools,
CMake, and Ninja, a colleague can make native macOS plug-in builds with:

```bash
xcode-select -p >/dev/null || xcode-select --install
brew install cmake ninja pkgconf jack
./build/scripts/ensure_juce.sh
JUCE_SOURCE_DIR="$PWD/src/juce" ./src/groovebox/main.sh audio-build native
```

The Raspberry Pi image itself still requires a Linux host because its assembly
uses loop devices, ext4, and a Debian ARM64 sysroot.

For the current development A/B image profile, build a 29G writable-root image
with an 8G `/data` partition, provisioned login credentials, the normal non-RT kernel,
and a signed RAUC bundle:

```bash
sudo ./build/build_image.sh \
  --input build/base-image/2026-06-18-raspios-trixie-arm64-lite.img \
  --output build/output/artemis-ab-bootab-dev.img \
  --image-size 29G \
  --data-size 8G \
  --audio-codec cs4282p \
  --ab-boot-layout \
  --rauc-bundle \
  --rauc-keyring build/keyring/rauc-dev.cert.pem \
  --rauc-cert build/keyring/rauc-dev.cert.pem \
  --rauc-key $HOME/.config/artemis/signing/rauc-dev.key.pem \
  --no-rt-kernel \
  --user dev \
  --hostname artemis0x0001 \
  --writable-root
```

Managed audio defaults to 48 kHz with the `32/2` JACK profile. Alternate
supported profiles are boot-time image choices, for example
`--jack-profile 64/2`; the builder also accepts `128/2`, `128/3`, and `256/2`.
Houston and Launchpad validate the generated `/etc/artemis/audio.env` profile
and never resize the running server.

## Reusable Build Artifacts and Caches

The image builder uses `build/cache/` by default. It is deliberately ignored by
Git and persists downloaded apt packages, npm content, completed web assets, and
locally built Guitarix and SurgeXT packages between image builds. Override it with
`--build-cache-dir PATH`, disable it with `--no-build-cache`, or clear it when a
fully cold build is required:

```bash
sudo rm -rf build/cache
```

The cache affects build time only. Source hashes, package metadata, and output
hashes are still checked before an artifact is reused. Apt package indexes are
not cached: the builder continues to run one `apt-get update` so installs do not
use stale mirror metadata.

### Guitarix 0.47.1

Normal image builds install a complete, Cortex-A76-targeted `artemis-guitarix`
Debian package. They do not compile Guitarix silently. The package contains the executable, private
`libgxw` libraries, LV2 bundles, presets, impulse responses, translations, and
other Waf-installed resources; copying `/usr/bin/guitarix` alone is not a valid
substitute.

The default package profile uses `-mcpu=cortex-a76 -mtune=cortex-a76` and
requires both Guitarix's NAM host and NAM Core to compile with
`NAM_ENABLE_A2_FAST`. Since Artemis package revision 7, the build uses the
source-native A2/runtime integration in the pinned Guitarix fork. Guitarix may
reserve a large maximum NAM block, but each callback refreshes only its current
32/64/128-frame tail mirror instead of copying the full reservation through
all 23 layers.
The same source integration reports the concrete instantiated NAM class and selected
container child for the standalone NAM/SNAM plugins and both Multi NAM slots
through the cached bulk performance RPC.
The builder deliberately does not use Guitarix's
`--optimization` CPU auto-detection: an ARM64 QEMU chroot sees the x86 host's
`/proc/cpuinfo`, which can select an invalid `-march`. The explicit target is
reproducible on native and emulated builders, and the package build fails if
the verbose A2 compile command does not contain the required CPU, float-sample,
A2, and `-Ofast` flags. A compiled capability probe must also see Eigen's NEON
backend, four-float packets, and ARM FMA, while disassembly of the actual Waf
A2 object must contain vector `fmla` instructions.
The portable generic profile remains available only with
`ARTEMIS_GUITARIX_OPTIMIZATION=0`.

Houston selects the Full child of a compatible A2 container by default. The
image writes `HOUSTON_NAM_COMPUTE_PROFILE=a2-full` to
`/etc/artemis/kiosk.env`; every NAM load then sends `nam.size=1.0` before the
file selector. For a deliberate Lite comparison or rollback, build with
`ARTEMIS_NAM_COMPUTE_PROFILE=a2-lite`; this sends `nam.size=0.49`. The runtime
performance audit remains authoritative and must report `A2FastModel<8>` for
Full or `A2FastModel<3>` for Lite.

Build the optimized package once in a Debian 13 (trixie) ARM64 root filesystem
and retain the emitted `.deb` and `.deb.sha256`. Native compilation on a CM5 or
Pi 500+ is preferred. On a 2 GB device use two jobs, and put temporary build
data on a sufficiently large `/data` or external-storage filesystem:

```bash
. build/config/source-lock.env
guitarix_commit="$(git -C src/guitarix rev-parse --short=12 HEAD)"
guitarix_package="build/cache/guitarix/artemis-guitarix_0.47.1+artemis${ARTEMIS_LOCK_GUITARIX_PACKAGE_REVISION}.g${guitarix_commit}.artemis-cm5-cortex-a76_arm64.deb"
sudo env \
  ARTEMIS_GUITARIX_BUILD_JOBS=2 \
  ARTEMIS_GUITARIX_BUILD_WORKDIR=/data/artemis-build/guitarix-cm5 \
  ARTEMIS_GUITARIX_PACKAGE_REVISION="$ARTEMIS_LOCK_GUITARIX_PACKAGE_REVISION" \
  ./build/scripts/build_guitarix_package.sh \
  / \
  "$guitarix_package"
```

The first run installs the one-time compiler dependencies in that build
environment. A mounted Raspberry Pi OS rootfs can be passed instead of `/`
once its normal chroot runtime mounts (`/dev`, `/proc`, `/sys`) and DNS/network
access have been prepared.
The locked `./main.sh auto -b` uses two parallel jobs for both Guitarix and Surge on
the 8 GB ARM build host to avoid compiler OOM kills. If Guitarix still fails,
its complete Waf output is retained beside the expected package as
`PACKAGE.deb.build.log`, even though the disposable incomplete image is removed.
Large temporary source/build files use `/var/tmp/artemis-guitarix-package-build`
inside that root by default rather than `/tmp`, which is commonly a small
tmpfs. A dedicated path below `/data/artemis-build` is also accepted. Do not
use the running product root unless it has enough free space for build
dependencies and the temporary tree; the current 8 GB rootfs profile is meant
to run the appliance, not serve as the release builder.
This is the safe way to use a Pi 500+ as the native builder while its host OS is
Arch: enter or mount a matching Debian trixie ARM64 chroot/container and build
there. Do not transplant an Arch-linked binary or package into the image; its
glibc, libstdc++, Boost, and other library ABIs are not the Debian target ABI.

Copy the package and checksum into `build/cache/guitarix/` (or
`build/artifacts/guitarix/`) on the image-build host. The locked root
`./main.sh auto -b` expects the exact pair in `build/cache/guitarix/`, does not require
an initialized `src/guitarix` checkout, and excludes both that checkout and its
nested Git object database from the image. Regular direct
`build/build_image.sh` invocations automatically select a package whose
embedded Guitarix version, source commit, target OS, architecture, Cortex-A76
profile, and A2 verification all match. The `.deb` is staged only long enough
to install its runtime payload; neither the package file nor Guitarix source is
left in the completed image.
An explicit package can be supplied to the lower-level builder with:

```bash
sudo ./build/build_image.sh \
  --input build/base-image/raspios-trixie-arm64-lite.img \
  --output build/output/artemis.img \
  --guitarix-package /path/to/artemis-guitarix.deb
```

For a deliberate one-off source rebuild during image assembly, pass
`--build-guitarix-from-source`; the resulting package is cached for subsequent
builds. The explicit Cortex-A76 flags also make this QEMU fallback correct, but
it remains much slower than a native package build. Packages introduced solely
as compiler dependencies are removed again before assembly continues, although
a separate disposable package-builder root is still the faster and cleaner
release workflow. Missing, stale, corrupt,
wrong-architecture, or wrong-OS packages fail fast instead of falling back to
an unexpected hour-long compilation. For team distribution, keep the `.deb`
and checksum in release/object storage or Git LFS, then pass its path;
`build/artifacts/guitarix/` is also searched and is excluded from the finished
image.

An already working device is useful only if it retained a complete packaged
artifact. Its loose `/usr` installation spans hundreds of files and should not
be harvested by copying the executable.

### Factory Storage Sizing

The locked `./main.sh auto -b` now matches the deployed full boot A/B layout:
`p1` selector, `p2`/`p3` bootfs A/B, `p4` extended, `p5`/`p6` approximately
9.7 GiB rootfs A/B, and `p7` 8 GiB `/data`. A 29 GiB image with 8 GiB reserved
for data produces those slot sizes; the former 12 GiB reservation produced
only 7.74 GiB root slots and is not suitable for this device layout.

Both normal builds use `--auto-storage`. One 29 GiB image per profile fits
32, 64 and 128 GB cards that have at least 29 GiB of usable media. On a
**fresh full-image flash**, the builder's pending record on p7 authorizes
one expansion to the measured device end, rounded down to a MiB. The selector,
boot and root slots, disk ID, partition starts and PARTUUIDs stay fixed.
The initramfs checks the boot PARTUUID and slot. When growth is needed it
verifies the DOS chain and filesystem UUIDs, checks ext4 offline on the idle
disk, then reads the recovered factory record. Only a pending record can
authorize extending p4, the EBR link and p7. After rereading the table it
runs `resize2fs`. Fully sized cards skip the early mount and use the normal
pre-mount check for /data. See the [power-cut tests](tests/STORAGE_RECOVERY.md).
After /data mounts, `artemis-storage.service` completes the USB transaction
before local mounting and kiosk startup.

The default USB base is 4 GiB plus 75% of each additional MiB on p7.
`ARTEMIS_USB_GROWTH_PERCENT=50 scripts/artemis-build-trixie` changes the
factory split. Values from 0 through 100 are valid. The internal free-space
reserve defaults to 512 MiB (`ARTEMIS_USB_TRANSFER_RESERVE_BYTES`). On a
64,000,000,000-byte card the calculated p7 size is 39,531 MiB. USB accounts
for 27,600 MiB of that and protected storage for 11,931 MiB before overhead.
See [USB storage and recovery](USB_DATA_TRANSFER.md#factory-provisioning-and-recovery).

Direct `build_image.sh` builds keep fixed sizes unless explicitly given
`--auto-storage` with full boot A/B and a pinned kernel. With that option the
configured data and USB sizes are baselines. `--no-usb-transfer` leaves all
growth on ext4. Automatic sizing supports the builder's 512-byte-sector
DOS layout and the default /data/artemis path.

**Installing a signed update** delivers boot and root filesystems only.
No record on p7 means legacy storage, even with unused trailing sectors.
A completed record also skips sizing, including after rollback. Never create
a record to expand an existing unit. Before release, test both profiles on
disposable pre-change 32 GB installations with both ordinary and custom USB
sizes. Compare partition maps, ext4 and exFAT identities, backing inode,
byte counts and content hashes before and after signed trials, cold boots,
return installs and rollback. Exercise local and host ownership on hardware.

### Groovebox and Surge XT

Groovebox is copied as editable source, including `plugins/recorder8` and
`plugins/sequencer8`. The locked root build compiles both JUCE projects for
ARM64 and stages their deployable Standalone clients below
`build/work/groovebox-audio/artifacts/arm64`; those clients are installed to `/usr/bin`,
which is where Groovebox's audio stack discovers them. LV2 and VST3 are still
produced by native developer builds, but are not part of the appliance runtime.
On an ARM64 Linux build host this compilation uses the native compiler and
checks that the resulting GLIBC requirement does not exceed the locked Trixie
image's ABI. An x86_64 host continues to use the synced Debian ARM64 sysroot and
cross-compiler.
Their CMake build trees, the complete `third_party/` directory, the top-level
`src/juce` and build-only `src/cpp-httplib` checkouts, generated
`node_modules`, and nested Git object databases are excluded from the image.
The UI is built with the other browser assets on the host (or in the existing
chroot fallback), so the image contains `ui/dist` but not npm dependencies.
`/home/dev/groovebox` points at the installed source.

Surge XT follows the Guitarix artifact model. When the locked `.deb`/checksum
pair is present in `build/cache/surge/`, `./main.sh auto -b` consumes that exact package
and source commit; its image-install path does not inspect or copy the
materialized Surge checkout. When the cache is empty, the first `./main.sh auto -b`
run selects `--build-surge-from-source` automatically. That mode
temporarily stages the pinned Surge/JUCE inputs below `/data/artemis-build`,
builds only the ARM64 standalone target with Cortex-A76 release flags, packages
the stripped executable, Groovebox's small native JACK bridge, and
`/usr/share/surge-xt` runtime content, and removes
all source/build inputs and compiler-only packages. The verified `.deb` and
`.sha256` remain in `build/cache/surge/` on the build host, so subsequent runs
reuse them automatically. Use `--surge-package PATH` to reuse another package
explicitly. The developer command `src/groovebox/bin/build-surge.sh` produces a
native standalone executable, not this image-installable package.

The install path enforces `ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB` (600 MiB in
the locked runner). Because Surge is required by `./main.sh auto -b`, a missing,
invalid, or oversized package fails the image build rather than silently
publishing a bundle without the program. Optional lower-level builds may still
record an intentional omission in `/etc/artemis/surge.env`.
`build/scripts/report_groovebox_payload_size.sh` performs the pre-build storage
calculation without compiling anything.

After booting an image, confirm the build contract with:

```bash
grep -E '^(build_profile|optimization|target_cpu|nam_a2_fast|a2_compile_verified|source_integration|a2_ring_mirror|nam_runtime_identity|eigen_vectorization|eigen_float_packet_lanes|arm_fma|a2_neon_codegen_verified|a2_fmla_sites|cxxflags_release)=' \
  /etc/artemis/guitarix-source-version
dpkg-query -W -f='${Version}\n${binary:Package}\n' artemis-guitarix
```

The marker must report `artemis-cm5-cortex-a76`, `optimization=1`,
`target_cpu=cortex-a76`, `nam_a2_fast=1`, `a2_compile_verified=1`,
`a2_ring_mirror=current-block`,
`nam_runtime_identity=instantiated-dsp-v1`, `eigen_vectorization=neon`,
`eigen_float_packet_lanes=4`, `arm_fma=1`,
`a2_neon_codegen_verified=1`, a positive `a2_fmla_sites`, and compiler flags
containing `-mcpu=cortex-a76`. `source_integration` must match the source lock.
Houston's smoke trace must additionally report every active plugin slot. The
maximum supported topology is one authoritative standalone `NAM` Lite model
and two authoritative Multi NAM Full models per Guitarix lane: two
`A2FastModel<3>` / `a2-lite` identities plus four `A2FastModel<8>` / `a2-full`
identities overall. Package revision 5's legacy single-NAM payload remains
readable while devices are upgraded; in that case the audit labels the MNAM
rows as configured control-plane evidence. Run `performance_audit.py
--require-nam-runtime-profile a2-full` to require Full evidence in both lanes;
missing, stale, generic-fallback, or mismatched complete-inventory evidence
fails the audit.

### Web UI assets

The default `--app-build auto` mode builds Houston and Launchpad with the host's
native Node.js, caches each `dist/` tree by its complete input hash, and copies
only the portable static browser assets into the ARM64 image. Host
`node_modules` are never copied. This avoids recreating roughly 365 MiB of build
dependencies under QEMU and prevents those dependencies from bloating the
finished image.

Use `--app-build host` to require the fast path or `--app-build chroot` to force
the compatibility fallback. Houston's cache key includes its external Pytarix
model definitions as well as its UI tree, so model schema changes invalidate
the correct asset.

### Apt upgrade policy

`apt-get full-upgrade` is now opt-in. Dated, refreshed base images normally need
only the packages required by Artemis; use `--full-upgrade` deliberately for a
release/security refresh. `--no-full-upgrade` remains accepted and is the
default. A full upgrade can change the image kernel and userspace, so release
builds should record and test that choice.

## Flash Image

After the build completes, insert the target SD card or USB device and identify
the whole-device path:

```bash
lsblk -p
```

Replace `/dev/sdX` with the whole removable device, not a partition such as
`/dev/sdX1`, then flash the image:

```bash
sudo umount /dev/sdX?* 2>/dev/null || true
sudo dd if=build/output/artemis-a76-guitarix-rt-kernel-standard.img of=/dev/sdX bs=4M conv=fsync status=progress
sync
sudo eject /dev/sdX
```

If the device is a USB card reader that remains powered after `eject`, use:

```bash
udisksctl power-off -b /dev/sdX
```

By default the script:

1. Copies the input image to the output path.
2. Expands the output image to `10G`.
3. Reserves `4G` for an ext4 partition labeled `ARTEMIS-DATA`, mounted at
   `/data`.
4. Mounts the root, boot and data partitions through a loop device.
5. Configures offline initramfs generation with `MODULES=most`, before any
   package operation can invoke `update-initramfs` inside the image chroot.
6. Installs the minimal Wayland/Chromium stack, builds or reuses the locked
   Artemis labwc Debian package, installs Plymouth, and installs the validated,
   prebuilt Artemis Guitarix Debian package. The labwc package is built from
   pinned 0.8.4 source plus the pinned Artemis permanent cursor-suppression
   patch, then cached under `build/cache/labwc` for later image builds. The
   supplied
   `build/config/splash_screen.png` is installed as the static Plymouth theme
   and embedded into every target initramfs after package installation.
7. Applies Artemis `config.txt` and `cmdline.txt` changes.
   I2C is enabled with `dtparam=i2c_arm=on`, `i2c-dev` is loaded at boot, and
   `i2c-tools` is installed for target-side diagnostics.
8. Builds and installs the selected hardware audio codec support. The default
   profile is `cs4282p`, which installs the Artemis CS4282P machine driver, its
   overlay, and a pinned upstream CS530x codec backport. The default backport
   sources are vendored in `src/kernel/cs4282p/vendor/cs530x`, verified with
   SHA-256, and copied locally on each build; this step needs no GitHub download.
   A custom `--cs4282p-codec-ref` still downloads that ref from upstream.
   The backport includes
   an Artemis fix for live input/output volume latching and the correct
   -127.5 dB to 0 dB mixer scale. At boot,
   `artemis-audio-codec-init.service` enables ADC1/2 and sets every input and
   output control to `100%` (`0 dB`) before JACK starts. The codec remains
   fixed at full scale; runtime gain staging is handled by Guitarix. Calibrated
   NAM models use a hidden common `+12 dBu @ 0 dBFS` reference by default. Set
   `ARTEMIS_NAM_REFERENCE_LEVEL_DBU` while configuring the image to the measured
   Artemis analog reference; this does not add or alter Houston NAM gain controls.
   With `--rt-kernel`,
   the builder first installs and pins the Raspberry Pi PREEMPT_RT kernel, then
   builds the codec modules against that RT release.
   The optional `pcm3060` profile remains available and installs its Artemis
   machine driver, overlay, and codec modules for the image kernel.
9. Enables SSH, creates/configures the `lite` user, and disables Raspberry Pi
   OS first-boot user configuration prompts.
10. Copies this repository to `/home/lite/artemis-os`. Git metadata and SSH credential directories are excluded.
11. Creates transitional `/home/lite/houston`, `/home/lite/launchpad` and
   `/home/lite/artemis-fw` symlinks.
12. Creates `/data/artemis` for app state, logs, caches, Chromium profiles and
    Houston data, and bind-mounts selected system persistence paths from
    `/data/system`.
13. Creates a preallocated 2G exFAT user-files image under `/data`, with local
    Downloads, Recordings, Imports, and Updates folders.
14. Installs the on-demand CM5 USB mass-storage helper and local-mount service.
15. Installs the cached host-built Houston/Launchpad web assets when available,
    then runs Launchpad, artemis-fw and Houston initialization without repeating
    the UI dependency installs. Auto mode retains a chroot fallback.
16. Installs and enables `artemis-kiosk.service`. Kernel, udev, and systemd
    status text is kept off the display; the framebuffer-oriented Plymouth
    image hands off to its equivalent Wayland-oriented image, which is removed
    after Launchpad reports that its UI has painted. Launchpad is the offline
    recovery control plane: firmware,
    codec, JACK, Guitarix, and persistent-data failures do not gate its startup,
    and hardware initialization runs after Chromium launches. JACK remains the
    sole audio owner. The two Guitarix services use isolated writable
    config/cache/state roots in `/run`, remain restartable without stopping the
    kiosk, and are reconciled by Houston's bounded graph/stack recovery worker.
17. Applies read-only-root readiness fixes and explicitly configures `/` as
    writable unless `--read-only-root` is passed.
18. Installs RAUC configuration, the public keyring, required kernel module
    loading, and slot-neutral fstab entries.
19. Runs static image validation.
20. For `--ab-layout` images, unmounts the image, builds a signed RAUC verity
    bundle from rootfs A, and verifies the bundle with the configured keyring.
21. Writes an S3-ready JSON release manifest after the bundle passes
    verification.

Default builds require the data partition. Use `--no-data-partition` only for
an explicit legacy/debug image; otherwise validation fails if the
`ARTEMIS-DATA` partition is not mounted and configured during the build.

Plymouth uses the panel's native KMS orientation, while the Wayland kiosk needs
a `270` degree output transform. Labwc applies that transform synchronously
before starting the Wayland copy of the splash; Launchpad and Houston are told
not to submit it again later. This preserves the correct final orientation
without visibly rotating an already-painted splash. Plymouth uses the
framebuffer-oriented `splash_screen.png`; swaybg uses the corresponding upright
`splash_screen_wayland.png`. `--wayland-transform` remains available for
displays installed in another orientation. Custom splash builds should set both
`ARTEMIS_SPLASH_IMAGE` and `ARTEMIS_WAYLAND_SPLASH_IMAGE`.

An existing writable device can receive the same correction without a bundle
rebuild. Pull this top-level repository on the device, then run:

```bash
sudo ./scripts/device/apply-display-rotation-hotfix.sh
```

The script repairs the persisted Labwc startup order, updates the installed
kiosk launchers, and restarts `artemis-kiosk.service`.

## Important Options

```bash
--user artemis
--password "$ARTEMIS_IMAGE_PASSWORD"
--hostname artemis
--wayland-transform 270
--audio-codec cs4282p
--audio-codec pcm3060
--no-audio-codec
--rt-kernel
--no-rt-kernel
--kernel-release 6.18.34+rpt-rpi-2712
--pcm3060-codec-ref rpi-6.18.y
--cs4282p-codec-ref 0e35b9b6ec0ffcc5e23cbdec09f5c622ad532b53
--app-build auto
--app-build host
--app-build chroot
--build-cache-dir build/cache
--no-build-cache
--guitarix-package /path/to/artemis-guitarix.deb
--build-guitarix-from-source
--full-upgrade
--no-full-upgrade
--rauc-keyring build/keyring/rauc-dev.cert.pem
--rauc-bundle
--no-rauc-bundle
--rauc-bundle-output build/output/artemis.raucb
--rauc-bundle-version artemis-001
--rauc-cert build/keyring/rauc-dev.cert.pem
--rauc-key $HOME/.config/artemis/signing/rauc-dev.key.pem
--rauc-intermediate build/keyring/rauc-intermediate.cert.pem
--release-manifest-output build/output/artemis.release.json
--release-channel development
--release-bundle-url https://updates.example.com/releases/0.9.0/artemis.raucb
--release-notes-url https://example.com/artemis/releases/0.9.0
--no-release-manifest
--image-size 12G
--data-size 4G
--usb-transfer-size 2G
--no-usb-transfer
--ab-layout
--ab-boot-layout
--single-rootfs
--no-resize
--no-data-partition
--read-only-root
--writable-root
--skip-app-init
--no-kiosk
--no-full-upgrade
```

## GitHub SSH credentials

All images, including development images, exclude GitHub SSH credentials.
Host SSH keys may be used to fetch sources on the build machine, but are never
installed in the target. Legacy credential options and environment inputs are
rejected. Image validation fails if client private keys are found in home,
root, application, temporary, or data directories. Device SSH host keys used
by the SSH server are separate from GitHub client credentials.

A successful RAUC bundle build also creates `<bundle-stem>.release.json` by
default. It contains the channel, compatible name, version, UTC release
timestamp, bundle URL, byte size, SHA-256, and the Artemis OS/submodule Git
revisions. The default bundle URL is its filename, which works when the updater
resolves it relative to JSON served from the same S3 prefix. Use
`--release-bundle-url` for an absolute CloudFront URL. Manifest creation is
atomic and only happens after RAUC has verified the completed bundle.

`--skip-app-init` is only valid with `--no-kiosk`. Kiosk images must include
the prebuilt Launchpad/Houston UI assets so first boot does not need network
access before the Wi-Fi setup screen is available.

Use `--audio-codec none` or `--no-audio-codec` for a development image that
should not install hardware codec boot config or kernel modules. For PCM3060,
the build selects the newest `rpi-2712` kernel release in the image by default
and derives the Raspberry Pi kernel source ref from that release. Override those
with `--kernel-release` and `--pcm3060-codec-ref` when pinning a known-good
kernel. For CS4282P, override `--cs4282p-codec-ref` only when intentionally
moving the CS530x backport source.

## Real-Time Kernel

Use `--rt-kernel` to build an image that boots Raspberry Pi's packaged
PREEMPT_RT kernel:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-rt.img \
  --rt-kernel
```

The builder installs `linux-image-rpi-v8-rt` and `linux-headers-rpi-v8-rt`,
copies the selected kernel, initramfs, DTBs and overlays into the firmware boot
partition, and appends explicit `kernel=` and `initramfs` lines to
`config.txt`. The selected codec modules are then built for the selected
`rpi-v8-rt` release.

To test against a specific packaged RT release, pass it explicitly:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-rt-6.12.47.img \
  --rt-kernel \
  --kernel-release 6.12.47+rpt-rpi-v8-rt
```

For A/B RAUC proofing, combine the RT kernel with the existing A/B flow:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-ab-rt.img \
  --ab-layout \
  --rt-kernel \
  --rauc-bundle-version artemis-ab-rt-001
```

Current Raspberry Pi packages provide `rpi-v8-rt` rather than an `rpi-2712-rt`
variant. Validation therefore expects an `rpi-v8-rt` release and
`CONFIG_PREEMPT_RT=y` when `--rt-kernel` is enabled. RT images also boot with
`threadirqs`. Before JACK starts, `artemis-audio-irq-audit.service` records the
configured IRQ action and each matching IRQ thread's scheduler class and
priority. Until an action name is confirmed from a production CM5's
`/proc/interrupts` and `/proc/irq/*/actions`, an unknown topology is a visible
warning rather than a startup failure. The audit is deliberately read-only:
CM5 RP1 audio uses shared DMA IRQs, so Artemis does not apply a FIFO priority
to an IRQ unless future target measurements establish a safe, exclusive IRQ.
Supply the matcher captured and verified for a production hardware/kernel
combination with `--audio-irq-pattern REGEX` (or
`ARTEMIS_AUDIO_IRQ_AUDIT_PATTERN`). It is written to the shared
`/etc/artemis/audio.env`; leaving it unset keeps strict release audits
fail-closed rather than attributing an unrelated or broadly shared IRQ to the
codec.

If the base image apt repositories do not provide Node.js `^20.19.0` or
`>=22.12.0`, the build stops before app initialization. Provide the
project-approved Node source as a chroot-runnable script:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-phase1.img \
  --node-setup-script ./local/install-node20-source.sh
```

The hook should install the apt source/keyring only. It runs before the build's
single `apt update`. The main package transaction installs `nodejs` plus Debian's
separate `npm` package when needed; Node.js packages that bundle and conflict
with `npm` are installed without the separate package.

## A/B Partition Layout

The default partition layout is still:

- `p1`: Raspberry Pi firmware boot partition, labeled `bootfs`.
- `p2`: rootfs.
- `p3`: ext4 `/data`, labeled `ARTEMIS-DATA`.

Use `--ab-layout` to build the rootfs-only manual proofing layout:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-ab-dev.img \
  --ab-layout
```

In rootfs-only A/B mode the builder creates:

- `p1`: Raspberry Pi firmware boot partition, labeled `bootfs`.
- `p2`: active rootfs A, copied from the input image.
- `p3`: inactive blank ext4 rootfs B, labeled `ARTEMIS-ROOT-B`.
- `p4`: ext4 `/data`, labeled `ARTEMIS-DATA`.

If `--image-size` is not provided, `--ab-layout` expands the image to `18G`
instead of the normal `10G` default. The `/data` size defaults to `4G`;
the remaining rootfs area is split evenly between A and B. Override with
`--image-size` and `--data-size` as needed.

Use `--ab-boot-layout` for the production OTA layout that can update
`config.txt`, `cmdline.txt`, kernels, initramfs files, DTBs and overlays with
the rootfs:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-ab-boot-dev.img \
  --ab-boot-layout
```

Full boot A/B mode creates:

- `p1`: FAT Raspberry Pi firmware selector with `autoboot.txt`.
- `p2`: FAT bootfs A.
- `p3`: FAT bootfs B.
- `p4`: extended partition container.
- `p5`: active rootfs A, copied from the input image.
- `p6`: inactive blank ext4 rootfs B.
- `p7`: ext4 `/data`, labeled `ARTEMIS-DATA`.

If `--image-size` is not provided, `--ab-boot-layout` expands the image to
`19G` by default. Bootfs A and B are each the same size as the source Raspberry
Pi OS boot partition. Rootfs A and B share the remaining space before `/data`.

The full A/B bootfs contains `cmdline.rootfs.0.txt` and
`cmdline.rootfs.1.txt`. `config.txt` uses Raspberry Pi's `boot_partition`
conditional filter to select the command line matching the boot partition, so
the same `bootfs.vfat` image can be installed into either boot slot.

## RAUC Basics

Every updateable rootfs includes the RAUC runtime packages:

- `rauc`
- `rauc-service`
- `squashfs-tools`
- `dmsetup`
- `dosfstools`
- `kmod`
- `raspi-utils`

The builder installs `/etc/rauc/system.conf`, `/etc/rauc/keyring.pem`, and
`/etc/modules-load.d/artemis-rauc.conf`. The keyring path must be a public PEM
certificate only; private signing keys must stay on the signing/build machine.
The default keyring path is `build/keyring/rauc-dev.cert.pem`, which is ignored
by git. Override it with:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-phase1.img \
  --rauc-keyring build/keyring/rauc-dev.cert.pem
```

Rootfs-only `--ab-layout` images keep `bootloader=noop` and
`activate-installed=false` for manual A/B proofing. Full `--ab-boot-layout`
images use `bootloader=custom`, `activate-installed=true`, and install a custom
Raspberry Pi firmware backend at `/usr/lib/rauc/artemis-rpi-firmware-boot`.
Slot devices are written as generated PARTUUID paths so installed systems do
not rely on mutable kernel device names.

The builder also makes `/etc/fstab` slot-neutral:

- `/` mounts from `/dev/root`.
- Rootfs-only A/B keeps `/boot/firmware` on `LABEL=bootfs`.
- Full boot A/B mounts the active bootfs with
  `artemis-bootfs.mount-active.service`.
- `/data` mounts from `LABEL=ARTEMIS-DATA`.

For RAUC verity streaming, the target loads `dm_mod`, `dm_verity`, `nbd`,
`loop`, and `squashfs` at boot.

## RAUC Bundle Building

`--ab-layout` and `--ab-boot-layout` build and verify a signed RAUC bundle by
default. The default bundle path is the output image path with a `.raucb`
suffix:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-ab-dev.img \
  --ab-boot-layout \
  --rauc-bundle-version artemis-ab-dev-001
```

The bundle is built after static validation and after the image has been
unmounted, so payloads are copied from clean filesystems. Rootfs-only A/B
bundles contain `rootfs.ext4`; full boot A/B bundles contain both
`rootfs.ext4` and `bootfs.vfat`. The builder signs with `--rauc-cert` and
`--rauc-key`, then verifies the finished bundle with `--rauc-keyring`.
Development defaults are:

- `--rauc-keyring build/keyring/rauc-dev.cert.pem`
- `--rauc-cert build/keyring/rauc-dev.cert.pem`
- `--rauc-key $HOME/.config/artemis/signing/rauc-dev.key.pem`

To rebuild only the RAUC bundle from an already-created image, call the bundle
helper directly. For the default development boot A/B image profile:

```bash
sudo ARTEMIS_AB_BOOT_LAYOUT=1 \
  ARTEMIS_RAUC_KEYRING=build/keyring/rauc-dev.cert.pem \
  ARTEMIS_RAUC_CERT=build/keyring/rauc-dev.cert.pem \
  ARTEMIS_RAUC_KEY=$HOME/.config/artemis/signing/rauc-dev.key.pem \
  ARTEMIS_RAUC_BUNDLE_VERSION=artemis-ab-bootab-dev \
  ./build/scripts/build_rauc_bundle.sh \
    build/output/artemis-ab-bootab-dev.img \
    build/output/artemis-ab-bootab-dev.raucb
```

Newer RAUC releases such as `1.15.x` generate image `sha256` and `size`
entries during bundle creation and reject manifests that pre-fill them. The
helper script leaves those fields to RAUC so the same flow works on both newer
Arch hosts and Debian-based hosts.

Override those paths for production signing, or pass `--no-rauc-bundle` when you
only need the partitioned image. `RAUC_KEY_PASSPHRASE` is passed through to the
host `rauc` tool for encrypted private keys.

## Production Read-Only Root

Development images boot with an explicit writable root filesystem by default.
Production images can opt into a boot-time read-only rootfs:

```bash
sudo ./build/build_image.sh \
  --input ~/Downloads/raspios-lite-arm64.img \
  --output build/output/artemis-production-ro.img \
  --read-only-root
```

`--read-only-root` requires the `/data` partition. It sets the kernel command
line to boot `/` read-only, changes the root entry in `/etc/fstab` to `ro`, and
mounts tmpfs at `/tmp` and `/var/tmp`. The normal `/data` bind mounts remain
writable for app state, Wi-Fi credentials, logs, NetworkManager state, shell
history and other profiled persistence.

Read-only images also bind `/var/lib/systemd/linger` from `/data/system/systemd-linger`
before logind starts. A small boot service creates the source on existing cards,
so bundle updates can add this state without replacing `/data`. The image
already provisions its layout and SSH service, so first-boot filesystem growth
and SSH-marker helpers are masked in read-only builds.

The default mode, or `--writable-root`, sets the kernel command line and root
entry in `/etc/fstab` to `rw` and removes the Artemis read-only mount block if
it is present.

Prefer this image-creation-time switch for production. A live
`mount -o remount,ro /` is useful as a smoke test, but it can fail on an already
running system because processes may hold writable rootfs handles.

## Failed Builds

If the build fails after the output image has been created, the script preserves
the incomplete image as `*.failed.img` next to the requested output path. This
keeps the normal output filename reserved for validated images while still
leaving a mountable artifact for debugging.

If the credential check finds a client private key, the builder deletes the
incomplete image instead of preserving it. Host credentials remain on the host.

After static validation and a clean unmount, the image is considered complete.
If later RAUC bundle creation fails, the script exits non-zero but leaves the
validated image at the requested output path so bundle signing can be retried.

Set `ARTEMIS_KEEP_FAILED_IMAGE=1` to leave the failed image at the requested
output path, or `ARTEMIS_REMOVE_FAILED_IMAGE=1` to restore the old cleanup
behavior.

## Permanent Cursor Suppression

Artemis does not rely on a transparent cursor theme or a labwc autostart
action. The image contains a patched labwc with the Artemis-specific
`--artemis-no-cursor` mode. In that mode the compositor seat starts with no
cursor image, rejects every later attempt to make it visible, and ignores
pointer and tablet client cursor surfaces.

`artemis-kiosk.service` runs `labwc --artemis-no-cursor-check` as an
`ExecStartPre` capability probe and refuses to launch an unpatched compositor.
Its `ExecStart` then selects `--artemis-no-cursor`. Because Launchpad is started
by labwc autostart, the probe and compositor policy are both in force before
Launchpad, the Wayland splash, Houston, or any application transition can be
displayed. The existing labwc touch setting remains
`mouseEmulation="no"`; it prevents touchscreen-to-mouse conversion and is
separate from compositor cursor suppression.

## Rescue Switch

The kiosk unit has this condition:

```text
ConditionPathExists=!/home/<user>/.skip-artemis-kiosk
```

Create that file over SSH to stop the kiosk from starting on the next boot:

```bash
touch ~/.skip-artemis-kiosk
sudo reboot
```

Remove it to restore kiosk startup.

The `/data` rescue switch also works and is the preferred path for
read-only-root rehearsals:

```bash
touch /data/artemis/state/.skip-artemis-kiosk
sudo reboot
```

## Persistent Data

Application state is rooted under `/data/artemis`. The kiosk environment points
Launchpad logs, Launchpad Chromium profile, Houston data, Houston logs, Houston
Chromium profile, labwc touch config and XDG cache/state paths there. User
downloads and recordings live on the separately mountable exFAT filesystem at
`/data/artemis/user-files`. With `--no-usb-transfer`, the same restricted
folder layout remains as ordinary directories on `ARTEMIS-DATA`, without a USB
gadget.

System persistence that is known to matter during Phase 1 is bind-mounted from
`/data/system`:

- `/etc/NetworkManager/system-connections` for Wi-Fi connection profiles and
  PSKs.
- `/var/lib/NetworkManager` for NetworkManager state.
  The image builder seeds this state with Wi-Fi enabled because the upstream
  Raspberry Pi OS Lite base image can carry `WirelessEnabled=false`.
- `/var/lib/bluetooth` for Bluetooth pairing state.
- `/var/lib/systemd/rfkill` for radio block/unblock state.
- `/var/lib/systemd/timesync` for systemd-timesync clock state.
- `/var/lib/alsa` for ALSA mixer state when present.
- `/var/lib/cloud` for cloud-init instance state.
- `/var/log` for system and boot logs.
- `/var/lib/systemd/backlight`, `/var/lib/systemd/timers`, and
  `/var/lib/systemd/random-seed` for systemd boot/runtime state.
- `/var/backups` for package/system backup files.
- OpenSSH reads host keys directly from `/data/system/ssh`. The SSH preparation service generates missing keys on mounted writable data, replaces known shared factory identities and keeps device keys across A/B switches. No private host keys may ship. Verify any changed fingerprint locally with `sudo ssh-keygen -lf /data/system/ssh/ssh_host_ed25519_key.pub` before connecting.

Read-only-root readiness support also disables the rootfs-backed
`dphys-swapfile` swapfile, removes `/var/swap`, routes `/etc/resolv.conf` to
`/run/NetworkManager/resolv.conf`, strips Raspberry Pi's first-boot `resize`
cmdline token, disables Python bytecode writes for the kiosk runtime, and
stores interactive shell state under `/data/artemis/state/shell`.

Run this on a booted target after exercising Wi-Fi, Houston settings, Chromium
localStorage, logs and audio:

```bash
sudo artemis_profile_persistence 30
```

The default report is intentionally compact. Use
`sudo artemis_profile_persistence 30 --limit 150` for more examples, or
`sudo artemis_profile_persistence 30 --all > /tmp/artemis-persistence.txt` for a
complete raw path list.

A correct `/data` image must show an `ARTEMIS-DATA` partition in `lsblk -f`,
`/data` in `findmnt`, `/data` entries in `/etc/fstab`, and
`/usr/local/bin/artemis_profile_persistence` on the target.

See [data-persistence-profile.md](data-persistence-profile.md) for the current
persistence profile and remaining read-only-root audit candidates.

See [USB_DATA_TRANSFER.md](USB_DATA_TRANSFER.md) for the CM5 configuration,
exclusive local/host mount workflow, update-bundle rules, recovery process, and
USB VID/PID production requirement.

## RAUC Boundary

`--ab-layout` remains the smaller manual rootfs-only proofing layout.
`--ab-boot-layout` is the automatic OTA layout: RAUC updates the inactive rootfs
and bootfs together, stages the inactive boot partition with Raspberry Pi
`tryboot`. The boot-health service waits for Launchpad's local UI to load its
catalog and paint, then requires the same live Launchpad and kiosk processes to
remain ready for ten seconds before marking the booted slot good. Merely starting
the kiosk or receiving an HTTP response cannot accept an update.

The check has a 180-second monotonic deadline. A failed trial is left uncommitted,
diagnostics are saved under `/data/rauc/boot-health/`, and the service marks it bad
and explicitly reboots only when the boot selector still names a different,
known-good primary slot. This lets Pi tryboot return to that primary. A failed
ordinary boot of the already-primary slot does not invalidate it or create a
reboot loop; it remains available for recovery. The systemd hardware watchdog
alone cannot detect an unhealthy UI while PID 1 continues running normally.
Rollback queues the normal `reboot.target` directly through PID 1, without
waiting for logind; a broken login/display-session service must not prevent
the rollback request. The 180-second deadline starts when the health service
starts, rather than at power-on.

Readiness includes the current boot ID, server instance and live process identity.
The Launchpad process must belong to the running kiosk's actual service or PAM
session cgroup. Launchpad deliberately latches its first successful UI render,
since enabling Houston autostart may immediately navigate away from that page;
this is a startup gate, not a continuous application or audio health guarantee.

For a read-only diagnostic, run
`sudo /usr/local/sbin/artemis_rauc_boot_health --check-only`.
This mode never marks slots or reboots, including on failure.

### Release announcement

Edit the version header and change bullets in the repository-root
[RELEASE_NOTES.md](../RELEASE_NOTES.md). The standard build uses its Artemis-OS
number in the bundle filename. The image builder embeds the product versions
and bullet list in `/usr/share/artemis/release-notes.json`. Its `version` field
matches the RAUC manifest version, including any explicit bundle version override.
Custom builds can supply another Markdown document or a legacy JSON announcement
with `--release-notes PATH`.

When Houston launches directly after a bundle update, Launchpad checks the running
trial slot against the known-good primary and the embedded bundle version.
Houston opens the illustrated notes as the splash ends and starts audio and the
interface behind them. The boot health service still waits for the running UI to
pass its stability check before accepting the slot and recording promotion in
`/run`. Launchpad uses that promotion record when it handles the announcement.
The foreground UI claims the notes before display, and Launchpad stores the
boot and build IDs on the shared data partition. A Git soft update uses the
updated checkout’s release document on its first boot. The build ID is embedded in the image
and copied into the generated public release manifest. Each image build generates
a fresh UUID unless `ARTEMIS_BUILD_ID` is set. For example, run
`ARTEMIS_BUILD_ID=2026-10-01T18:50:46Z ./scripts/build.sh` to supply a release ID;
use a new ID for each new image, even when the filename and version stay the same.
IDs are 1–160 letters, digits, `.`, `_`, `:`, `+` or `-`, beginning with a letter or
digit. When invoking the manifest generator separately, its required `--build-id`
must match the bundled image's `build_id` exactly. Do not generate a fresh ID just
for republishing the same bundle. Editing an existing online manifest alone does
not add the ID to the already-built image.

Launchpad compares build IDs for equality; it does not order them as versions.
Older images without an embedded ID may install the published release, while a
manifest without a valid ID fails the update check. Version names are still used
for display and the release announcement.

EEPROM/bootloader firmware updates are still out of scope. Very early failures
that prevent the Pi from resetting can still require physical recovery; tryboot
provides rollback after the next reset.


### SSH access in Launchpad

SSH remains enabled with the development account on newly built images. In
Launchpad's System page, disabling SSH stops its listeners and persists the
disabled state on `/data`. When enabling it again, choose and confirm a password
of at least six characters for the existing application account (`dev` on
images built with `--user dev`; otherwise the configured image user, default
`lite`). There are no character-mix requirements. The 128-byte maximum and the
ban on control characters are retained.

Launchpad displays that account's hostname and SSH command, with an IP-address
fallback. SSH logs into the account's normal home directory, with its existing
source-tree permissions, groups and sudo access. The configured password works
for SSH, sudo and other normal PAM password prompts. A salted yescrypt hash is
stored under `/data/system/ssh-access/<user>.password.hash`, readable only by
root, so it persists across A/B updates. New images lock password login until a password is provisioned.

New images no longer create `artemis-mod`. When upgrading an image that used
that account, the boot preparation service keeps SSH disabled until a password
is set for the application account in Launchpad. Existing `artemis-mod` files
on `/data` are left intact, but its old password is not adopted for `dev`.
Subsequent enable operations always prompt for a password again. Existing SSH
sessions may remain connected when the listener is disabled. This feature
requires an image with the matching helper and PAM configuration.

### 1.1.2 Update and Radio Policy

Full factory builds populate both root and boot slots after configuration. The second root retains its own ext4 identity. Only the factory data partition receives the pending record.

On compatible A/B installations, choose **Updates → USB** to install a trusted full update of either profile. The signed bundle sets the new storage policy. The install-check verifies hardware compatibility and accepts only a standard or SD production target. Neither the signed check nor the installed pre-install handler needs a profile marker or a particular release label on the running system. Unmarked incoming bundles are still rejected by the installed handler. Use slot rollback for recovery.

Earlier 1.1.2 test images have a local handler that requires the same profile. Install a revised update for the current profile and boot it successfully before switching profiles. Back up files and any local source changes first. Switching to SD production makes the system read-only and disables Prod to Dev. A writable standard installation still needs the development marker described in [Prod to Dev](../DOCS/PROD_TO_DEV.md).

Keep the standard feed at `manifest/manifest.json` and the SD feed at `manifest/manifest-sd.json`. Wi-Fi offers stay within the installed profile. Matching build IDs and equal numeric versions suppress downloads. Use USB for a deliberate profile switch or reinstall. Shipping 1.1.1 clients share a feed and lack the new parser. Check delivery on those clients before publication.

The 1.1.2 images mask BlueZ, its D-Bus service and controller helper units. Keep shared UART, Wi-Fi, rfkill state and audio libraries. Provisioning drops only the old receiver opt-in on a normal boot. Reset clears legacy pairing and receiver data. An older fallback slot can restore the previous software capabilities. Do not enable the receiver there.

### Owner Builds and Private Development

Use an ARM64 Linux host with loop devices, private mount namespaces and a trusted Debian 13 ARM64 builder at /opt/artemis-trixie. This wrapper enters an existing environment. Provision the host tools above plus Git, Python 3, sudo, OpenSSL, CMake, Ninja, a native compiler, JUCE development headers, Node and npm in that root. The host and builder need the same ubuntu UID and GID, a working sudo configuration, a regular builder /etc/resolv.conf and network access to the package and source mirrors. Use a dedicated machine for trusted sources. Allow room for a 29 GiB image, another copy of both slot payloads and build caches.

Use a normal clone at a real path below /home/ubuntu, outside hidden directories. Run the wrapper from that checkout. It validates and creates its mount destination. A separately installed wrapper needs ARTEMIS_REPO_ROOT set to the absolute checkout path. The signing directory is visible read-only in the builder. Keep only the key for the current build there. Never run untrusted code with access to a signing directory.

Place the ARM64 Raspberry Pi OS Lite image at build/base-image/2026-06-18-raspios-trixie-arm64-lite.img. Verify the uncompressed input before building.

~~~bash
echo 'e235fd24fc5f039c08daba7d3abc04aecc7313f979d16d2a3fdad29dd44c33a9  build/base-image/2026-06-18-raspios-trixie-arm64-lite.img' | sha256sum -c -
./scripts/artemis-build-trixie bash -ec 'id -un && sudo -n true && node -v && rauc --version'
~~~

Start from an approved checkout with every locked commit available. Designated Trinity maintainers may push directly to main and dev. Others work in forks and can optionally [submit changes](../DOCS/DEV.md). Run `./scripts/bootstrap.sh` for the full source
graph. It uses HTTPS, including nested legacy Trinity links. Private
maintainers with authorised keys can set `ARTEMIS_GIT_TRANSPORT=ssh` for
bootstrap or the Trixie wrapper. No global URL rewrite is needed. The
Guitarix and NeuralAmpModelerCore branch hints point to `trinity-main`.
Builds still use exact gitlinks. Device bootstrap omits build-only sources.

#### Sign Your Own Standard Card

Use a separate trusted ARM64 builder as `ubuntu`, from a clean approved checkout under `/home/ubuntu`, with the Trixie environment, base image and tools described above. The current wrapper mounts the signing directory into the build environment. Use a dedicated owner environment containing no Trinity keys. Do not expose keys to untrusted pull requests or CI.

**Once per owner installation**, generate a fresh pair. The example uses OpenSSL 3. The private key is unencrypted for unattended builds. Protect the file and keep a separate encrypted backup. Record the directory, fingerprint and expiry date privately.

```bash
set -eu
umask 077
mkdir -p "$HOME/.config/artemis/signing"
owner="$(mktemp -d "$HOME/.config/artemis/signing/owner.XXXXXXXX")"
openssl req -x509 -newkey rsa:3072 -noenc -days 365 -subj /CN=Artemis-Owner \
  -keyout "$owner/dev.key.pem" -out "$owner/dev.cert.pem"
chmod 600 "$owner/dev.key.pem"
printf 'Save this owner directory for future builds: %s\n' "$owner"
openssl x509 -in "$owner/dev.cert.pem" -noout -fingerprint -sha256 -dates
```

**For the first image and every update**, use the same directory. In a new shell, first set `owner` to the full path saved above. Keep earlier output safe before rebuilding under the same version.

```bash
set -eu
test -r "$owner/dev.key.pem" && test -r "$owner/dev.cert.pem" || exit 1
export ARTEMIS_REPO_ROOT="$PWD" ARTEMIS_RELEASE_CHANNEL=development
export ARTEMIS_RAUC_KEY="$owner/dev.key.pem"
export ARTEMIS_RAUC_CERT="$owner/dev.cert.pem"
export ARTEMIS_RAUC_KEYRING="$ARTEMIS_RAUC_CERT"
./scripts/artemis-build-trixie ./scripts/build.sh
rauc --keyring="$ARTEMIS_RAUC_CERT" info build/output/artemis_os_standard_V1.1.2.raucb
```

The first build creates a standard factory image trusting the owner's public certificate. To make a compressed copy while retaining the raw image, allow sufficient space and run the following once for that image.

```bash
xz -T2 -k build/output/artemis-a76-guitarix-rt-kernel-standard.img
xz -t build/output/artemis-a76-guitarix-rt-kernel-standard.img.xz
```

Back up data and flash the verified image to a **separate spare card**. Keep the official card intact. For a later change, commit it, rebuild with the same pair, verify the new build ID and apply the matching standard `.raucb` through **Launchpad → Updates → USB**. Verify the changed build after reboot. Plan certificate renewal before expiry. A newly generated key is not trusted by an existing installation. Loss of the pair may require fresh media and a data restore.

See [RAUC signing and verification](https://rauc.readthedocs.io/en/latest/advanced.html) and [OpenSSL req](https://docs.openssl.org/3.0/man1/openssl-req/). Never package a private key, credentials or session data with a build or handoff.

To return, power off and reinsert your untouched original card, or reflash a separate card with a verified official factory image. Restore compatible player data from your backup. A RAUC update requires a matching installed trust domain.
