# Artemis PCM3060 Manual Bring-Up

These notes cover the manual PCM3060 bring-up path for the current
`artemis-pcm3060-driver` source tree. This is intentionally separate from the
image builder while the driver is being proven on hardware.

The known-good Artemis inspected during bring-up was running:

- Kernel: `6.12.47+rpt-rpi-2712`
- Overlay: `/boot/firmware/overlays/artemis-pcm3060.dtbo`
- Machine driver: `snd_soc_artemis_pcm3060`
- Codec I2C driver: `snd_soc_pcm3060_i2c`
- Driver diagnostic string: `2026-04-21-diag-4`

Known-good runtime hashes from that machine:

```text
ffd9ffbeb076e898f0d788e418b2f446165ae28a4ebd68adcfe130bfbf54e015  /boot/firmware/overlays/artemis-pcm3060.dtbo
f35a552096f23da3b93de07d466a66936d85241eb9453b7e5c7f66c3f7e6a973  /lib/modules/6.12.47+rpt-rpi-2712/updates/snd-soc-artemis-pcm3060.ko.xz
2ca7a6564c3e0faf34422e57db6119935336ac4937c7949986529f7ced5a5177  /lib/modules/6.12.47+rpt-rpi-2712/updates/snd-soc-pcm3060-i2c.ko.xz
```

The first successful manual bring-up on the new Lite image used:

- Kernel: `6.18.34+rpt-rpi-2712`
- Built locally: `snd-soc-artemis-pcm3060.ko`
- Built from Raspberry Pi kernel source: `snd-soc-pcm3060.ko` and
  `snd-soc-pcm3060-i2c.ko`
- ALSA card name: `PCM3060`
- JACK device form: `hw:PCM3060,0` for playback and `hw:PCM3060,1` for capture
- Houston Guitarix clients: `houston_vl1_*` and `houston_vl2_*`

## Known Working Manual Sequence

This is the condensed sequence for a fresh manual bring-up:

1. Transfer `/home/lite/artemis-pcm3060-driver` onto the Pi.
2. Install build dependencies and matching kernel headers.
3. Build `snd-soc-artemis-pcm3060.ko`.
4. Compile `artemis-pcm3060.dtbo` from `artemis-pcm3060-overlay.dts`.
5. Build the Raspberry Pi PCM3060 codec modules for the exact running kernel.
6. Install all three modules into `/lib/modules/$(uname -r)/updates`.
7. Install the overlay into `/boot/firmware/overlays/artemis-pcm3060.dtbo`.
8. Enable `dtparam=i2c_arm=on`, `dtparam=i2s=on`, `gpio=4=a0,np`, and
   `dtoverlay=artemis-pcm3060` in `/boot/firmware/config.txt`.
9. Reboot and confirm the PCM3060 ALSA card appears.
10. Add realtime audio limits for `lite` and `artemis-kiosk.service`.
11. Confirm Houston starts JACK and both Guitarix instances.
12. Confirm Houston sees the JACK ports. Houston-side capture/tuner routing can
    be adjusted later in Houston itself.

## Transfer Source To The Pi

From the development machine:

```bash
rsync -avz --progress \
  ./src/kernel/pcm3060/artemis-pcm3060-driver/ \
  lite@artemis.local:/home/lite/artemis-pcm3060-driver/
```

If `.local` resolution is unreliable, use the Pi IP address:

```bash
rsync -avz --progress \
  ./src/kernel/pcm3060/artemis-pcm3060-driver/ \
  lite@192.168.1.26:/home/lite/artemis-pcm3060-driver/
```

On the Pi:

```bash
find /home/lite/artemis-pcm3060-driver -maxdepth 1 -type f | sort
```

## Source Layout

Expected source directory on the Pi:

```text
/home/lite/artemis-pcm3060-driver
```

Expected files:

```text
Makefile
snd-soc-artemis-pcm3060.c
artemis-pcm3060-overlay.dts
```

The current Makefile builds only the Artemis ASoC machine driver:

```text
snd-soc-artemis-pcm3060.ko
```

It does not build `snd-soc-pcm3060-i2c.ko`. Check whether the codec driver is
already present before testing audio.

## Install Build Dependencies

Run on the Artemis Pi:

```bash
sudo apt-get update
sudo apt-get install -y \
  build-essential \
  device-tree-compiler \
  linux-headers-rpi-2712 \
  xz-utils
```

`linux-headers-rpi-2712` is the Raspberry Pi 5 / CM5 header meta-package on
Raspberry Pi OS Trixie. Older guides may mention `raspberrypi-kernel-headers`;
that package is not available on current Trixie images.

If the meta-package is not available or installs headers for a newer kernel,
inspect the available packages:

```bash
apt-cache search '^linux-headers.*rpi'
apt-cache policy linux-headers-rpi-2712 "linux-headers-$(uname -r)"
```

When the exact running-kernel headers are available, this is also valid:

```bash
sudo apt-get install -y "linux-headers-$(uname -r)"
```

If apt only offers newer headers, upgrade the kernel and reboot before building:

```bash
sudo apt-get full-upgrade -y
sudo reboot
```

Check that the headers match the running kernel:

```bash
uname -r
ls -ld /lib/modules/$(uname -r)/build
```

If `/lib/modules/$(uname -r)/build` is missing, the installed headers do not
match the running kernel. Upgrade/reboot the Pi or install the matching headers
before building the module.

## Build the Kernel Module

```bash
cd /home/lite/artemis-pcm3060-driver
make clean
make
```

Expected result:

```text
snd-soc-artemis-pcm3060.ko
```

Inspect the built module:

```bash
modinfo ./snd-soc-artemis-pcm3060.ko | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
```

The `vermagic` line must match `uname -r`.

## Build the Device-Tree Overlay

```bash
cd /home/lite/artemis-pcm3060-driver
dtc -@ -I dts -O dtb \
  -o artemis-pcm3060.dtbo \
  artemis-pcm3060-overlay.dts
```

Expected result:

```text
artemis-pcm3060.dtbo
```

Optional sanity check:

```bash
fdtdump artemis-pcm3060.dtbo 2>/dev/null | grep -Ei 'artemis-pcm3060|pcm3060|i2s|i2c'
```

## Install the Driver and Overlay

Install the machine driver:

```bash
cd /home/lite/artemis-pcm3060-driver
xz -zkf snd-soc-artemis-pcm3060.ko

sudo install -d /lib/modules/$(uname -r)/updates
sudo install -m 0644 \
  snd-soc-artemis-pcm3060.ko.xz \
  /lib/modules/$(uname -r)/updates/snd-soc-artemis-pcm3060.ko.xz

sudo depmod -a
```

Install the overlay:

```bash
sudo install -m 0644 \
  artemis-pcm3060.dtbo \
  /boot/firmware/overlays/artemis-pcm3060.dtbo
```

## Check the Codec Driver

The known-good Artemis also loads `snd_soc_pcm3060_i2c` from the module updates
directory. Check whether the new Pi already has it:

```bash
modinfo snd_soc_pcm3060 | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
modinfo snd_soc_pcm3060_i2c | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
```

If those commands fail, the machine driver can probe the platform device but the
PCM3060 I2C codec will not bind. For manual bring-up on the Raspberry Pi 6.18
kernel, build the common codec module and I2C transport from Raspberry Pi's
kernel source files:

```bash
mkdir -p /home/lite/pcm3060-codec-driver
cd /home/lite/pcm3060-codec-driver

curl -fsSLO https://raw.githubusercontent.com/raspberrypi/linux/rpi-6.18.y/sound/soc/codecs/pcm3060.c
curl -fsSLO https://raw.githubusercontent.com/raspberrypi/linux/rpi-6.18.y/sound/soc/codecs/pcm3060.h
curl -fsSLO https://raw.githubusercontent.com/raspberrypi/linux/rpi-6.18.y/sound/soc/codecs/pcm3060-i2c.c

{
  printf '%s\n' 'obj-m += snd-soc-pcm3060.o'
  printf '%s\n' 'obj-m += snd-soc-pcm3060-i2c.o'
  printf '%s\n' ''
  printf '%s\n' 'snd-soc-pcm3060-y := pcm3060.o'
  printf '%s\n' 'snd-soc-pcm3060-i2c-y := pcm3060-i2c.o'
  printf '%s\n' ''
  printf '%s\n' 'KDIR ?= /lib/modules/$(shell uname -r)/build'
  printf '%s\n' 'PWD := $(shell pwd)'
  printf '%s\n' ''
  printf '%s\n' 'all:'
  printf '\t%s\n' '$(MAKE) -C $(KDIR) M=$(PWD) modules'
  printf '%s\n' ''
  printf '%s\n' 'clean:'
  printf '\t%s\n' '$(MAKE) -C $(KDIR) M=$(PWD) clean'
} > Makefile

make clean
make
```

Do not use GNU make's `.RECIPEPREFIX` in this Makefile. It can leak into the
kernel build and make Kbuild reject its own tab-prefixed recipes with `missing
separator`.

Expected outputs:

```text
snd-soc-pcm3060.ko
snd-soc-pcm3060-i2c.ko
```

Inspect both modules before installing:

```bash
modinfo ./snd-soc-pcm3060.ko | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
modinfo ./snd-soc-pcm3060-i2c.ko | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
```

The `vermagic` lines must match `uname -r`.

Install both modules into the running kernel's updates directory:

```bash
cd /home/lite/pcm3060-codec-driver
xz -zkf snd-soc-pcm3060.ko
xz -zkf snd-soc-pcm3060-i2c.ko

sudo install -d /lib/modules/$(uname -r)/updates
sudo install -m 0644 \
  snd-soc-pcm3060.ko.xz \
  /lib/modules/$(uname -r)/updates/snd-soc-pcm3060.ko.xz
sudo install -m 0644 \
  snd-soc-pcm3060-i2c.ko.xz \
  /lib/modules/$(uname -r)/updates/snd-soc-pcm3060-i2c.ko.xz

sudo depmod -a
```

Then confirm module lookup:

```bash
modinfo snd_soc_pcm3060 | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
modinfo snd_soc_pcm3060_i2c | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\):/p'
```

Do not copy a `.ko` built for a different kernel version. Check `vermagic` with
`modinfo` before installing.

## Enable the Overlay

Edit the Pi boot config:

```bash
sudo nano /boot/firmware/config.txt
```

Ensure these lines are present in the `[all]` section or another section that
applies to the CM5:

```ini
dtparam=i2c_arm=on
dtparam=i2s=on
gpio=4=a0,np
dtoverlay=artemis-pcm3060
```

Then reboot:

```bash
sudo reboot
```

## Validate After Reboot

Confirm the modules loaded:

```bash
lsmod | grep -Ei 'pcm3060|artemis|snd_soc'
modinfo snd_soc_artemis_pcm3060 | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\|srcversion\):/p'
modinfo snd_soc_pcm3060_i2c | sed -n '/^\(filename\|description\|alias\|depends\|vermagic\|srcversion\):/p'
```

Confirm the device bindings:

```bash
for dev in /sys/bus/platform/devices/* /sys/bus/i2c/devices/*; do
  [ -L "$dev/driver" ] || continue
  target="$(readlink -f "$dev/driver")"
  case "$dev $target" in
    *pcm3060*|*artemis*|*i2s*|*sound*)
      echo "$dev -> $target"
      [ -f "$dev/modalias" ] && sed 's/^/  modalias: /' "$dev/modalias"
      ;;
  esac
done
```

Expected bindings include:

```text
/sys/bus/platform/devices/artemis-pcm3060 -> /sys/bus/platform/drivers/artemis-pcm3060
/sys/bus/i2c/devices/1-0046 -> /sys/bus/i2c/drivers/pcm3060
```

Confirm ALSA card and streams:

```bash
cat /proc/asound/cards
cat /proc/asound/pcm
aplay -l
arecord -l
```

Expected card/PCM shape:

```text
card N: PCM3060 [Artemis PCM3060]
Playback pcm3060-dac-0
Capture pcm3060-adc-1
```

Check kernel logs:

```bash
dmesg | grep -iE 'pcm3060|artemis|i2s|asoc|sound|codec'
```

Known-good logs include:

```text
snd_soc_pcm3060_i2c: loading out-of-tree module taints kernel.
artemis-pcm3060 artemis-pcm3060: Artemis PCM3060 probe diag=2026-04-21-diag-4
artemis-pcm3060 artemis-pcm3060: Artemis PCM3060 sound card registered
```

## Basic Audio Smoke Tests

Replace `2` with the actual PCM3060 card number shown by `cat /proc/asound/cards`.

Playback:

```bash
speaker-test -D hw:PCM3060,0 -c 2 -r 48000 -F S24_LE -t sine
```

Capture:

```bash
arecord -D hw:PCM3060,1 -f S24_LE -r 48000 -c 2 -d 5 /tmp/pcm3060-test.wav
aplay -D hw:PCM3060,0 /tmp/pcm3060-test.wav
```

JACK:

```bash
jackd -d alsa -P hw:PCM3060,0 -C hw:PCM3060,1 -r 48000 -p 64 -n 2
```

The card number can change between boots/images. `hw:PCM3060` is preferred over
`hw:0`, `hw:1`, or `hw:2`.

If JACK says `default server already active`, a JACK server is already running.
Check it instead of starting a second one:

```bash
pgrep -af 'jackd|jackdmp|guitarix'
jack_lsp
```

Use `jack_lsp -c` to see connections:

```bash
jack_lsp -c
```

Expected ports after Houston has started:

```text
system:capture_1
system:capture_2
system:playback_1
system:playback_2
houston_vl1_amp:in_0
houston_vl1_fx:out_0
houston_vl2_amp:in_0
houston_vl2_fx:out_0
```

If JACK starts and exposes capture/playback ports, Houston should be able to
launch Guitarix instances after its audio stack starts.

## Realtime Audio Permissions

If Guitarix or JACK logs contain messages like these:

```text
Cannot lock down ... memory area
Cannot use real-time scheduling
JackClient::AcquireSelfRealTime error
```

add the kiosk user to the `audio` group and install realtime limits:

```bash
sudo usermod -aG audio lite

sudo tee /etc/security/limits.d/artemis-audio.conf >/dev/null <<'EOF'
@audio   -  rtprio     95
@audio   -  memlock    unlimited
@audio   -  nice      -19
lite     -  rtprio     95
lite     -  memlock    unlimited
lite     -  nice      -19
EOF
```

For the systemd kiosk service, prefer writing the drop-in directly during manual
bring-up. This avoids `systemctl edit` opening an empty editor session and then
discarding the change:

```bash
sudo install -d /etc/systemd/system/artemis-kiosk.service.d
sudo tee /etc/systemd/system/artemis-kiosk.service.d/override.conf >/dev/null <<'EOF'
[Service]
LimitRTPRIO=95
LimitMEMLOCK=infinity
LimitNICE=-19
EOF

sudo systemctl daemon-reload
sudo systemctl restart artemis-kiosk.service
```

Validate the active service limits:

```bash
systemctl show artemis-kiosk.service -p LimitRTPRIO -p LimitMEMLOCK -p LimitNICE
```

`LimitNICE=39` is an acceptable `systemctl show` representation for the
configured `LimitNICE=-19`.

Then check that fresh Guitarix log entries no longer contain realtime or memlock
warnings:

```bash
tail -n 80 /home/lite/houston/data/logs/guitarix-vl1.log
tail -n 80 /home/lite/houston/data/logs/guitarix-vl2.log
```

To avoid reading old failures, truncate the logs before restarting the kiosk:

```bash
: > /home/lite/houston/data/logs/guitarix-vl1.log
: > /home/lite/houston/data/logs/guitarix-vl2.log

sudo systemctl restart artemis-kiosk.service
sleep 15

tail -n 80 /home/lite/houston/data/logs/guitarix-vl1.log
tail -n 80 /home/lite/houston/data/logs/guitarix-vl2.log
```

## Houston JACK Routing Notes

Houston does not care which ALSA card number the PCM3060 receives after JACK has
started. The Houston graph is built from JACK ports:

```text
system:capture_1
system:capture_2
system:playback_1
system:playback_2
```

Check the active routing:

```bash
sleep 15
pgrep -af 'jackd|jackdmp|guitarix|houston_tuner_service'
jack_lsp -c
```

If the tuner or input-channel behavior is wrong, leave that as a Houston routing
configuration task rather than patching the PCM3060 bring-up. The codec bring-up
is complete once JACK exposes the expected capture/playback ports and Houston
can create its Guitarix clients.

## Troubleshooting

If `modinfo snd_soc_artemis_pcm3060` fails:

```bash
sudo depmod -a
find /lib/modules/$(uname -r) -iname '*artemis*pcm3060*' -print
```

If the module exists but does not load, check kernel compatibility:

```bash
uname -r
modinfo /lib/modules/$(uname -r)/updates/snd-soc-artemis-pcm3060.ko.xz | grep vermagic
```

If the platform driver binds but no ALSA card appears, check that the codec
driver is present and that the I2C device exists:

```bash
modinfo snd_soc_pcm3060_i2c
ls -l /sys/bus/i2c/devices/*0046* 2>/dev/null
dmesg | grep -iE 'pcm3060|i2c|asoc|defer|failed|error'
```

If the overlay is not applying, check boot config and overlay presence:

```bash
grep -nEi 'i2s|i2c_arm|gpio=4|artemis-pcm3060' /boot/firmware/config.txt
ls -l /boot/firmware/overlays/artemis-pcm3060.dtbo
sudo vcdbg log msg 2>/dev/null | grep -iE 'artemis|pcm3060|overlay|dtparam'
```

If capture/playback devices exist but JACK refuses to start, inspect ALSA stream
caps and Houston logs:

```bash
cat /proc/asound/pcm
dmesg | grep -iE 'PCM3060 Playback|PCM3060 Capture|runtime|hw_params'
tail -n 200 /home/lite/houston/data/logs/jackd.log
tail -n 200 /home/lite/houston/data/logs/loading_screen_status.json
```
