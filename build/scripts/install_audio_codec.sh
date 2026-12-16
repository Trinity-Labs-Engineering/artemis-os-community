#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

CS4282P_VENDORED_REF=0e35b9b6ec0ffcc5e23cbdec09f5c622ad532b53

usage() {
  cat <<'USAGE'
Usage: install_audio_codec.sh ROOT_DIR

Builds and installs the selected hardware audio codec support into a mounted
image.

Optional:
  ARTEMIS_AUDIO_CODEC=pcm3060|cs4282p|none
                                       Hardware codec, default: cs4282p
  ARTEMIS_KERNEL_RELEASE=RELEASE       Target /lib/modules release, default: auto
  ARTEMIS_PCM3060_CODEC_REF=REF        Raspberry Pi linux ref, default: auto
  ARTEMIS_CS4282P_CODEC_REF=REF        upstream linux ref for CS4282P codec
                                       modules, default: vendored mainline commit
                                       (other refs are downloaded)
USAGE
}

pcm3060_ref_for_kernel_release() {
  local release="$1"

  if [[ "$release" =~ ^([0-9]+)\.([0-9]+)\. ]]; then
    printf 'rpi-%s.%s.y\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
    return 0
  fi

  die "could not infer Raspberry Pi linux ref from kernel release: $release"
}

validate_git_ref() {
  case "$1" in
    ''|*[!a-zA-Z0-9._/-]*)
      die "invalid git ref '$1'"
      ;;
  esac
}

install_pcm3060() {
  local root_dir="$1"
  local kernel_release="$2"
  local codec_ref="$3"
  local repo_root="$4"
  local machine_src machine_dst chroot_script

  machine_src="$repo_root/src/kernel/pcm3060/artemis-pcm3060-driver"
  machine_dst="$root_dir/usr/src/artemis-pcm3060-driver"
  chroot_script="$root_dir/tmp/artemis-install-pcm3060.sh"

  for required in \
    "$machine_src/Makefile" \
    "$machine_src/snd-soc-artemis-pcm3060.c" \
    "$machine_src/artemis-pcm3060-overlay.dts"
  do
    [ -f "$required" ] || die "missing PCM3060 source file: $required"
  done

  log "copying PCM3060 machine driver source"
  mkdir -p "$machine_dst" "$root_dir/tmp"
  rsync -a --delete "$machine_src/" "$machine_dst/"

  cat > "$chroot_script" <<'PCM3060_INSTALL'
#!/usr/bin/env bash
set -euo pipefail

kernel_release="$1"
codec_ref="$2"
machine_dir="/usr/src/artemis-pcm3060-driver"
codec_dir="/usr/src/artemis-pcm3060-codec-driver"
kbuild_dir="/lib/modules/$kernel_release/build"
updates_dir="/lib/modules/$kernel_release/updates"

die() {
  printf '[artemis-build] error: %s\n' "$*" >&2
  exit 1
}

require_file() {
  [ -f "$1" ] || die "expected file was not created: $1"
}

check_vermagic() {
  local module="$1"
  local vermagic

  vermagic="$(modinfo -F vermagic "$module")"
  case "$vermagic" in
    "$kernel_release"|"$kernel_release "*) ;;
    *)
      die "$module vermagic '$vermagic' does not match target kernel '$kernel_release'"
      ;;
  esac
}

[ -d "$kbuild_dir" ] || die "kernel headers not installed for $kernel_release at $kbuild_dir"

cd "$machine_dir"
make KDIR="$kbuild_dir" clean
make KDIR="$kbuild_dir"
dtc -@ -I dts -O dtb -o artemis-pcm3060.dtbo artemis-pcm3060-overlay.dts

require_file snd-soc-artemis-pcm3060.ko
require_file artemis-pcm3060.dtbo
check_vermagic ./snd-soc-artemis-pcm3060.ko

xz -zkf snd-soc-artemis-pcm3060.ko
install -d "$updates_dir"
install -m 0644 snd-soc-artemis-pcm3060.ko.xz "$updates_dir/snd-soc-artemis-pcm3060.ko.xz"
install -d /boot/firmware/overlays
install -m 0644 artemis-pcm3060.dtbo /boot/firmware/overlays/artemis-pcm3060.dtbo

rm -rf "$codec_dir"
install -d "$codec_dir"
cd "$codec_dir"

url_base="https://raw.githubusercontent.com/raspberrypi/linux/$codec_ref/sound/soc/codecs"
curl -fSL --retry 8 --retry-all-errors --retry-delay 15 --connect-timeout 30 -O "$url_base/pcm3060.c"
curl -fSL --retry 8 --retry-all-errors --retry-delay 15 --connect-timeout 30 -O "$url_base/pcm3060.h"
curl -fSL --retry 8 --retry-all-errors --retry-delay 15 --connect-timeout 30 -O "$url_base/pcm3060-i2c.c"

cat > Makefile <<'MAKEFILE'
obj-m += snd-soc-pcm3060.o
obj-m += snd-soc-pcm3060-i2c.o

snd-soc-pcm3060-y := pcm3060.o
snd-soc-pcm3060-i2c-y := pcm3060-i2c.o

KDIR ?= /lib/modules/$(shell uname -r)/build
PWD := $(shell pwd)

all:
	$(MAKE) -C $(KDIR) M=$(PWD) modules

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean
MAKEFILE

make KDIR="$kbuild_dir" clean
make KDIR="$kbuild_dir"

for module in snd-soc-pcm3060 snd-soc-pcm3060-i2c; do
  require_file "$module.ko"
  check_vermagic "./$module.ko"
  xz -zkf "$module.ko"
  install -m 0644 "$module.ko.xz" "$updates_dir/$module.ko.xz"
done

depmod -a "$kernel_release"
PCM3060_INSTALL
  chmod +x "$chroot_script"

  log "building PCM3060 modules for $kernel_release using raspberrypi/linux $codec_ref"
  "$CHROOT" "$root_dir" /tmp/artemis-install-pcm3060.sh "$kernel_release" "$codec_ref"
  rm -f "$chroot_script"

  log "installed PCM3060 modules and overlay for $kernel_release"
}

install_cs4282p() {
  local root_dir="$1"
  local kernel_release="$2"
  local codec_ref="$3"
  local repo_root="$4"
  local machine_src machine_dst chroot_script codec_vendor codec_dst required
  local codec_source=download

  machine_src="$repo_root/src/kernel/cs4282p/artemis-cs4282p-driver"
  machine_dst="$root_dir/usr/src/artemis-cs4282p-driver"
  chroot_script="$root_dir/tmp/artemis-install-cs4282p.sh"
  codec_vendor="$repo_root/src/kernel/cs4282p/vendor/cs530x"
  codec_dst="$root_dir/usr/src/artemis-cs4282p-codec-driver"

  for required in \
    "$machine_src/Makefile" \
    "$machine_src/snd-soc-artemis-cs4282p.c" \
    "$machine_src/artemis-cs4282p-overlay.dts" \
    "$machine_src/cs530x-volume-controls.patch"
  do
    [ -f "$required" ] || die "missing CS4282P source file: $required"
  done

  log "copying CS4282P machine driver source"
  mkdir -p "$machine_dst" "$root_dir/tmp"
  rsync -a --delete "$machine_src/" "$machine_dst/"

  if [ "$codec_ref" = "$CS4282P_VENDORED_REF" ]; then
    for required in cs530x.c cs530x.h cs530x-i2c.c LICENSE SHA256SUMS; do
      [ -f "$codec_vendor/$required" ] || die "missing vendored CS530x file: $codec_vendor/$required"
    done
    require_cmd sha256sum
    (cd "$codec_vendor" && sha256sum --check --status SHA256SUMS) ||
      die "vendored CS530x checksum verification failed: $codec_vendor"

    log "using verified vendored CS530x sources for $codec_ref (no download)"
    # Always stage pristine sources: the chroot applies compatibility/volume
    # patches, including when retrying installation into the same image.
    rm -rf "$codec_dst"
    mkdir -p "$codec_dst"
    rsync -a "$codec_vendor/" "$codec_dst/"
    codec_source=vendored
  fi

  cat > "$chroot_script" <<'CS4282P_INSTALL'
#!/usr/bin/env bash
set -euo pipefail

kernel_release="$1"
codec_ref="$2"
codec_source="$3"
machine_dir="/usr/src/artemis-cs4282p-driver"
codec_dir="/usr/src/artemis-cs4282p-codec-driver"
kbuild_dir="/lib/modules/$kernel_release/build"
updates_dir="/lib/modules/$kernel_release/updates"

die() {
  printf '[artemis-build] error: %s\n' "$*" >&2
  exit 1
}

require_file() {
  [ -f "$1" ] || die "expected file was not created: $1"
}

check_vermagic() {
  local module="$1"
  local vermagic

  vermagic="$(modinfo -F vermagic "$module")"
  case "$vermagic" in
    "$kernel_release"|"$kernel_release "*) ;;
    *)
      die "$module vermagic '$vermagic' does not match target kernel '$kernel_release'"
      ;;
  esac
}

patch_namespace_compat() {
  [ -f "$kbuild_dir/include/linux/module.h" ] || return 0

  if ! grep -q '__stringify(ns)' "$kbuild_dir/include/linux/module.h"; then
    return 0
  fi

  sed -i \
    -e 's/MODULE_IMPORT_NS("SND_SOC_CS530X")/MODULE_IMPORT_NS(SND_SOC_CS530X)/g' \
    -e 's/EXPORT_SYMBOL_NS_GPL(cs530x_regmap_i2c, "SND_SOC_CS530X")/EXPORT_SYMBOL_NS_GPL(cs530x_regmap_i2c, SND_SOC_CS530X)/g' \
    -e 's/EXPORT_SYMBOL_NS_GPL(cs530x_regmap_spi, "SND_SOC_CS530X")/EXPORT_SYMBOL_NS_GPL(cs530x_regmap_spi, SND_SOC_CS530X)/g' \
    -e 's/EXPORT_SYMBOL_NS_GPL(cs530x_probe, "SND_SOC_CS530X")/EXPORT_SYMBOL_NS_GPL(cs530x_probe, SND_SOC_CS530X)/g' \
    cs530x.c cs530x-i2c.c cs530x.h
}

patch_soc_api_compat() {
  local component_header="$kbuild_dir/include/sound/soc-component.h"

  [ -f "$component_header" ] || return 0

  if grep -q 'snd_soc_component_to_dapm' "$component_header"; then
    return 0
  fi

  sed -i 's/snd_soc_component_to_dapm/snd_soc_component_get_dapm/g' cs530x.c
}

patch_cs530x_volume_controls() {
  git apply --check "$machine_dir/cs530x-volume-controls.patch" ||
    die "CS530x volume-control patch does not apply to $codec_ref"
  git apply "$machine_dir/cs530x-volume-controls.patch"
}

[ -d "$kbuild_dir" ] || die "kernel headers not installed for $kernel_release at $kbuild_dir"

cd "$machine_dir"
make KDIR="$kbuild_dir" clean
make KDIR="$kbuild_dir"
dtc -@ -I dts -O dtb -o artemis-cs4282p.dtbo artemis-cs4282p-overlay.dts

require_file snd-soc-artemis-cs4282p.ko
require_file artemis-cs4282p.dtbo
check_vermagic ./snd-soc-artemis-cs4282p.ko

xz -zkf snd-soc-artemis-cs4282p.ko
install -d "$updates_dir"
install -m 0644 snd-soc-artemis-cs4282p.ko.xz "$updates_dir/snd-soc-artemis-cs4282p.ko.xz"
install -d /boot/firmware/overlays
install -m 0644 artemis-cs4282p.dtbo /boot/firmware/overlays/artemis-cs4282p.dtbo

if [ "$codec_source" = download ]; then
  rm -rf "$codec_dir"
  install -d "$codec_dir"
  cd "$codec_dir"

  url_base="https://raw.githubusercontent.com/torvalds/linux/$codec_ref/sound/soc/codecs"
  for codec_file in cs530x.c cs530x.h cs530x-i2c.c; do
    printf '[artemis-build] downloading %s\n' "$url_base/$codec_file"
    curl -fSL --retry 8 --retry-all-errors --retry-delay 15 --connect-timeout 30 -O "$url_base/$codec_file"
  done
else
  cd "$codec_dir"
fi

grep -q 'cirrus,cs4282' cs530x-i2c.c ||
  die "cs530x-i2c.c from $codec_ref does not support cirrus,cs4282"
grep -q 'CS4282' cs530x.h ||
  die "cs530x.h from $codec_ref does not define CS4282"

patch_cs530x_volume_controls
patch_namespace_compat
patch_soc_api_compat

cat > Makefile <<'MAKEFILE'
obj-m += snd-soc-cs530x.o
obj-m += snd-soc-cs530x-i2c.o

snd-soc-cs530x-y := cs530x.o
snd-soc-cs530x-i2c-y := cs530x-i2c.o

KDIR ?= /lib/modules/$(shell uname -r)/build
PWD := $(shell pwd)

all:
	$(MAKE) -C $(KDIR) M=$(PWD) modules

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean
MAKEFILE

make KDIR="$kbuild_dir" clean
make KDIR="$kbuild_dir"

for module in snd-soc-cs530x snd-soc-cs530x-i2c; do
  require_file "$module.ko"
  check_vermagic "./$module.ko"
  xz -zkf "$module.ko"
  install -m 0644 "$module.ko.xz" "$updates_dir/$module.ko.xz"
done

depmod -a "$kernel_release"
CS4282P_INSTALL
  chmod +x "$chroot_script"

  log "building CS4282P modules for $kernel_release using torvalds/linux $codec_ref"
  "$CHROOT" "$root_dir" /tmp/artemis-install-cs4282p.sh "$kernel_release" "$codec_ref" "$codec_source"
  rm -f "$chroot_script"

  log "installed CS4282P modules and overlay for $kernel_release"
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root
require_cmd rsync

ROOT_DIR="$1"
CHROOT="$SCRIPT_DIR/chroot_exec.sh"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
AUDIO_CODEC="${ARTEMIS_AUDIO_CODEC:-cs4282p}"

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -d "$REPO_ROOT" ] || die "repo root not found: $REPO_ROOT"
validate_audio_codec_name "$AUDIO_CODEC"

case "$AUDIO_CODEC" in
  none)
    log "skipping hardware audio codec installation"
    exit 0
    ;;
  pcm3060)
    KERNEL_RELEASE="$(select_kernel_release "$ROOT_DIR" "${ARTEMIS_KERNEL_RELEASE:-}")"
    PCM3060_CODEC_REF="${ARTEMIS_PCM3060_CODEC_REF:-auto}"
    if [ "$PCM3060_CODEC_REF" = "auto" ]; then
      PCM3060_CODEC_REF="$(pcm3060_ref_for_kernel_release "$KERNEL_RELEASE")"
    fi
    validate_git_ref "$PCM3060_CODEC_REF"
    install_pcm3060 "$ROOT_DIR" "$KERNEL_RELEASE" "$PCM3060_CODEC_REF" "$REPO_ROOT"
    ;;
  cs4282p)
    KERNEL_RELEASE="$(select_kernel_release "$ROOT_DIR" "${ARTEMIS_KERNEL_RELEASE:-}")"
    CS4282P_CODEC_REF="${ARTEMIS_CS4282P_CODEC_REF:-$CS4282P_VENDORED_REF}"
    validate_git_ref "$CS4282P_CODEC_REF"
    install_cs4282p "$ROOT_DIR" "$KERNEL_RELEASE" "$CS4282P_CODEC_REF" "$REPO_ROOT"
    ;;
  *)
    die "unsupported audio codec '$AUDIO_CODEC'; supported values: pcm3060, cs4282p, none"
    ;;
esac
