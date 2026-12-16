#!/usr/bin/env bash
set -u

section() {
  printf '\n==== %s ====\n' "$1"
}

run() {
  printf '\n$ %s\n' "$*"
  "$@" 2>&1 || true
}

run_sh() {
  printf '\n$ %s\n' "$*"
  sh -c "$*" 2>&1 || true
}

sudo_if_available() {
  if command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
    sudo "$@"
  else
    "$@"
  fi
}

module_report() {
  local module="$1"

  printf '\n-- %s --\n' "$module"
  if ! modinfo "$module" >/dev/null 2>&1; then
    printf 'modinfo: unavailable\n'
    return 0
  fi

  modinfo "$module" 2>&1 | sed -n '/^\(filename\|version\|description\|author\|license\|alias\|depends\|vermagic\|srcversion\):/p'

  local filename
  filename="$(modinfo -n "$module" 2>/dev/null || true)"
  if [ -n "$filename" ] && [ -e "$filename" ]; then
    sha256sum "$filename" 2>/dev/null || true
    ls -l "$filename" 2>/dev/null || true
  fi

  if [ -d "/sys/module/$module" ]; then
    printf 'sysfs: /sys/module/%s\n' "$module"
  fi
}

section "System"
run uname -a
run_sh 'cat /etc/os-release 2>/dev/null | sed -n "1,8p"'

section "Boot Config"
for config in /boot/firmware/config.txt /boot/config.txt; do
  if [ -f "$config" ]; then
    run_sh "grep -nEi 'pcm3060|artemis-pcm3060|i2s|dtoverlay|dtparam|gpio=4' '$config'"
  fi
done
run_sh 'ls -l /boot/firmware/overlays/*pcm3060* /boot/firmware/overlays/*artemis* 2>/dev/null'
run_sh 'sha256sum /boot/firmware/overlays/*pcm3060* /boot/firmware/overlays/*artemis* 2>/dev/null'

section "Loaded Modules"
run_sh 'lsmod | grep -Ei "pcm3060|artemis|snd_soc|bcm2835_i2s"'
for module in \
  snd_soc_artemis_pcm3060 \
  snd_soc_pcm3060_i2c \
  snd_soc_pcm3060 \
  snd_soc_bcm2835_i2s \
  snd_soc_simple_card \
  snd_soc_core; do
  module_report "$module"
done

section "Installed PCM3060 Module Files"
kernel_release="$(uname -r)"
run_sh "find '/lib/modules/$kernel_release' -type f \\( -iname '*pcm3060*' -o -iname '*artemis*' \\) -print -exec sha256sum {} \\; 2>/dev/null"

section "Device Tree Runtime"
run_sh 'tr "\0" "\n" </proc/device-tree/model 2>/dev/null'
run_sh 'find /proc/device-tree -maxdepth 5 \( -iname "*pcm3060*" -o -iname "*sound*" -o -iname "*i2s*" -o -iname "*codec*" \) -print 2>/dev/null'
run_sh 'for node in /proc/device-tree/sound /proc/device-tree/*sound* /proc/device-tree/*/*pcm3060* /proc/device-tree/*/*sound*; do [ -e "$node" ] || continue; echo "-- $node"; for prop in compatible status model name; do [ -f "$node/$prop" ] && printf "%s: " "$prop" && tr "\0" " " <"$node/$prop" && echo; done; done'

section "Bound Kernel Drivers"
run_sh 'for dev in /sys/bus/platform/devices/* /sys/bus/i2c/devices/*; do [ -L "$dev/driver" ] || continue; target="$(readlink -f "$dev/driver")"; case "$dev $target" in *pcm3060*|*artemis*|*sound*|*i2s*|*asoc*) echo "$dev -> $target"; [ -f "$dev/modalias" ] && sed "s/^/  modalias: /" "$dev/modalias";; esac; done'

section "ALSA"
run_sh 'cat /proc/asound/cards 2>/dev/null'
run_sh 'cat /proc/asound/pcm 2>/dev/null'
run aplay -l
run arecord -l

section "Kernel Log"
if command -v dmesg >/dev/null 2>&1; then
  printf '\n$ dmesg | grep -iE "pcm3060|artemis|i2s|asoc|sound|codec"\n'
  sudo_if_available dmesg 2>&1 | grep -iE "pcm3060|artemis|i2s|asoc|sound|codec" || true
fi

if [ "$#" -gt 0 ]; then
  section "Candidate Driver Trees"
  for root in "$@"; do
    [ -e "$root" ] || continue
    printf '\n-- %s --\n' "$root"
    find "$root" -maxdepth 6 \( \
      -iname '*pcm3060*' -o \
      -iname '*artemis*' -o \
      -iname '*.ko' -o \
      -iname '*.ko.xz' -o \
      -iname '*.dtbo' -o \
      -iname '*.dts' \
    \) -print 2>/dev/null | sort
    find "$root" -maxdepth 6 -type f \( -iname '*.ko' -o -iname '*.ko.xz' -o -iname '*.dtbo' \) -exec sha256sum {} \; 2>/dev/null
  done
fi
