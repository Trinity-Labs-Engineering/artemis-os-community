#!/usr/bin/env bash
# Build the ARM64 plugin services used by Artemis and stage their tracked binaries.
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
sysroot="${ARTEMIS_ARM64_SYSROOT:-${GROOVEBOX_ARM64_SYSROOT:-${ARM_SYSROOT:-${PI_SYSROOT:-/opt/pi-sysroot}}}}"
build_type="${CMAKE_BUILD_TYPE:-Release}"

usage() {
  cat <<'EOF'
Usage: ./main.sh plugin [plugin ...]
       ./main.sh plugin -i
       ./main.sh plugin -s <user>@<ip-or-hostname>

Build ARM64 plugin services and stage the binaries used by the checkout.
With no plugin names, builds the device services.

Options:
  -i, --init  Install the host dependencies for ARM64 cross-compilation.
  -s, --sync  Sync and validate the ARM64 sysroot from the target device.

On ARM64 hosts, builds can use the matching GCC/G++ synced from the device.
Install build-essential on the device before syncing its sysroot.

Plugins:
  tuner       houston_tuner_service (houston/yin-tuner)
  meter       houston_meter_service (houston/meter)
  recorder    recorder8 (groovebox/recorder8)
  sequencer   sequencer8 (groovebox/sequencer8)
  spectrum    Artemis Spectrum (waveforms/spectrum)
  compressor  Optional standalone Artemis Compressor monitor (waveforms/compressor)
EOF
}

die() {
  printf 'plugin.sh: %s\n' "$*" >&2
  exit 1
}

run_as_root() {
  if ((EUID == 0)); then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    die "root access is required to install packages (install sudo or run as root)"
  fi
}

target_gcc_version() {
  if [[ -d "$sysroot/usr/include/c++" ]]; then
    find "$sysroot/usr/include/c++" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' \
      | sed -n '/^[0-9][0-9]*$/p' | sort -V | tail -n1
  fi
}

compiler_matches_target() {
  local compiler="$1" major="$2" version machine
  version="$("$compiler" -dumpfullversion 2>/dev/null)" || return 1
  machine="$("$compiler" -dumpmachine 2>/dev/null)" || return 1
  [[ "$version" == "$major" || "$version" == "$major".* ]] \
    && [[ "$machine" == aarch64*-linux-gnu* ]]
}

prepare_arm64_compilers() {
  local major cc="" cxx="" candidate candidate_cxx tool wrapper_dir
  sysroot="$(cd -- "$sysroot" && pwd -P)"
  [[ "${prepared_compiler_sysroot:-}" != "$sysroot" ]] || return 0
  major="$(target_gcc_version)"
  [[ -n "$major" ]] || die "sysroot has no versioned C++ headers; install build-essential on the target, then run ./main.sh plugin -s <user>@<device>"

  # Prefer an installed, matching cross-toolchain. Versioned Debian commands
  # are sufficient; the unversioned alternatives may be absent or too new.
  for candidate in "aarch64-linux-gnu-gcc-$major" aarch64-linux-gnu-gcc; do
    candidate_cxx="${candidate%gcc*}g++${candidate##*gcc}"
    if compiler_matches_target "$candidate" "$major" \
      && compiler_matches_target "$candidate_cxx" "$major"; then
      cc="$(command -v "$candidate")"
      cxx="$(command -v "$candidate_cxx")"
      break
    fi
  done

  # On ARM64 the synced Debian compiler can run directly. GCC relocates its
  # libexec and C++ header paths relative to this executable. Do not put the
  # entire sysroot/bin on PATH: JUCE's host tools must still use host tools and
  # the synced binutils may need Debian-only shared libraries.
  if [[ -z "$cc" ]]; then
    case "$(uname -m)" in
      aarch64|arm64)
        for candidate in "$sysroot/usr/bin/aarch64-linux-gnu-gcc-$major" "gcc-$major" gcc; do
          candidate_cxx="${candidate%gcc*}g++${candidate##*gcc}"
          if compiler_matches_target "$candidate" "$major" \
            && compiler_matches_target "$candidate_cxx" "$major"; then
            cc="$(command -v "$candidate")"
            cxx="$(command -v "$candidate_cxx")"
            break
          fi
        done
        ;;
    esac
  fi
  [[ -n "$cc" ]] || die "sysroot requires ARM64 GCC/G++ $major. Install matching compilers, or on an ARM64 host install build-essential on the device and sync again with ./main.sh plugin -s <user>@<device>"

  # Expose only target-prefixed commands, leaving gcc/g++ for native juceaide.
  # Separate paths per compiler keep existing CMake caches and sysroots apart.
  wrapper_dir="$repo_root/build/work/plugin-toolchains/$(printf '%s\n%s\n' "$cc" "$cxx" | cksum | awk '{print $1}')"
  mkdir -p "$wrapper_dir"
  for tool in gcc g++; do
    candidate="$cc"
    [[ "$tool" != g++ ]] || candidate="$cxx"
    printf '#!/usr/bin/env bash\nexec %q "$@"\n' "$candidate" > "$wrapper_dir/aarch64-linux-gnu-$tool-$major"
    chmod +x "$wrapper_dir/aarch64-linux-gnu-$tool-$major"
    ln -sfn "aarch64-linux-gnu-$tool-$major" "$wrapper_dir/aarch64-linux-gnu-$tool"
  done
  export PATH="$wrapper_dir:$PATH"
  prepared_compiler_sysroot="$sysroot"
  printf 'Using ARM64 GCC %s: %s\n' "$major" "$cc"
}

init_dependencies() {
  local os_id="" os_like="" target_gcc_major=""
  [[ -r /etc/os-release ]] || die "cannot identify this Linux distribution; install the ARM64 cross-toolchain manually"
  # shellcheck disable=SC1091
  source /etc/os-release
  os_id="${ID:-}"
  os_like="${ID_LIKE:-}"

  case " $os_id $os_like " in
    *" arch "*)
      local -a compiler_packages=(gcc)
      case "$(uname -m)" in
        aarch64|arm64) ;;
        *) compiler_packages+=(aarch64-linux-gnu-gcc) ;;
      esac
      run_as_root pacman -S --needed \
        base-devel cmake ninja file pkgconf python rsync openssh "${compiler_packages[@]}"
      ;;
    *" debian "*|*" ubuntu "*)
      target_gcc_major="$(target_gcc_version)"
      run_as_root apt-get update
      run_as_root apt-get install -y \
        build-essential cmake ninja-build file pkg-config python3 rsync openssh-client \
        gcc-aarch64-linux-gnu g++-aarch64-linux-gnu
      if [[ -n "$target_gcc_major" ]]; then
        run_as_root apt-get install -y \
          "gcc-${target_gcc_major}-aarch64-linux-gnu" \
          "g++-${target_gcc_major}-aarch64-linux-gnu"
      fi
      ;;
    *)
      die "unsupported distribution ($os_id); install cmake, ninja, file, rsync, and the aarch64-linux-gnu GCC/G++ cross-toolchain"
      ;;
  esac

  if [[ ! -d "$sysroot/usr/include" ]]; then
    printf '\nHost dependencies are installed, but an ARM64 device sysroot is still required.\n' >&2
    printf 'Sync one with:\n' >&2
    printf '  ./main.sh plugin -s %q\n' "${ARTEMIS_PI_HOST:-artemis@raspberrypi.local}" >&2
    printf 'Set ARTEMIS_PI_HOST to change the suggested device address.\n' >&2
  else
    prepare_arm64_compilers
    printf 'Host dependencies installed; ARM64 sysroot found at %s\n' "$sysroot"
  fi
}

sync_sysroot() {
  local target="$1"
  local sync_script="$repo_root/src/houston/plugins/meter/scripts/sync-pi-sysroot.sh"
  local command_name

  [[ "$target" == *@* ]] && [[ "$target" != @* ]] && [[ "$target" != *@ ]] \
    || die "sync target must be in the form <user>@<ip-or-hostname>"
  [[ "$target" != *[[:space:]]* ]] || die "sync target must not contain whitespace"
  for command_name in ssh rsync readelf python3; do
    command -v "$command_name" >/dev/null 2>&1 || die "required command not found: $command_name (run ./main.sh plugin -i)"
  done

  printf 'Synchronising ARM64 sysroot from %s into %s\n' "$target" "$sysroot"
  if ! ssh "$target" 'sudo -n rsync --version >/dev/null'; then
    cat >&2 <<EOF

The target accepted SSH, but it does not allow non-interactive sudo for rsync.
On the target, run the following once (replace dev if you use another account):

  echo 'dev ALL=(root) NOPASSWD: /usr/bin/rsync' | sudo tee /etc/sudoers.d/artemis-sysroot
  sudo chmod 440 /etc/sudoers.d/artemis-sysroot
  sudo visudo -cf /etc/sudoers.d/artemis-sysroot

Then verify it from this machine with:

  ssh $target 'sudo -n rsync --version'
EOF
    return 1
  fi
  if ! PI_SYSROOT="$sysroot" "$sync_script" "$target"; then
    cat >&2 <<EOF

The sysroot was not updated successfully after SSH and remote sudo were verified.
Check that the target libraries and rsync service are available, then retry. You
can also confirm the account is reachable with:

  ssh $target

If you want the sync to run without SSH password prompts, install an SSH public
key for that user.
EOF
    return 1
  fi
}

stage_binary() {
  local source="$1" destination="$2" temporary

  [[ -x "$source" ]] || die "expected executable was not built: $source"
  file "$source" | grep -Eq 'ARM aarch64|ARM64' || die "expected an ARM64 executable: $source"

  mkdir -p "$(dirname -- "$destination")"
  temporary="${destination}.plugin-sh.$$"
  trap 'rm -f -- "$temporary"' RETURN
  install -m 0755 "$source" "$temporary"
  mv -f -- "$temporary" "$destination"
  trap - RETURN
  printf 'Staged %s\n' "${destination#"$repo_root"/}"
}

require_cross_build_environment() {
  local command_name
  for command_name in cmake ninja file; do
    command -v "$command_name" >/dev/null 2>&1 || die "required command not found: $command_name (run ./main.sh plugin -i)"
  done
  [[ -d "$sysroot/usr/include" ]] || die "ARM64 sysroot not found at $sysroot; run ./main.sh plugin -i, then sync the target sysroot"
  sysroot="$(cd -- "$sysroot" && pwd -P)"
  prepare_arm64_compilers
  export ARTEMIS_ARM64_SYSROOT="$sysroot"
  export GROOVEBOX_ARM64_SYSROOT="$sysroot"
}

reset_stale_juceaide_cache() {
  local build_dir="$1"
  local cache="$build_dir/JUCE/tools/CMakeCache.txt"
  local cached_source=""

  [[ -f "$cache" ]] || return 0
  cached_source="$(sed -n 's#^CMAKE_HOME_DIRECTORY:INTERNAL=##p' "$cache" | head -n1)"
  if [[ -n "$cached_source" && "$cached_source" != "$repo_root/src/juce" ]]; then
    printf 'Removing stale juceaide cache for %s (was configured from %s)\n' \
      "${build_dir#"$repo_root"/}" "$cached_source"
    cmake -E remove_directory "$build_dir/JUCE"
  fi
}

build_tuner() {
  local source_dir="$repo_root/src/houston/plugins/yin-tuner"
  local build_dir="${TUNER_ARM64_BUILD_DIR:-$source_dir/build-arm64}"
  local output="$build_dir/bin/houston_tuner_service"

  cmake -S "$source_dir" -B "$build_dir" -G Ninja \
    -UCMAKE_C_FLAGS \
    -UCMAKE_CXX_FLAGS \
    -UCMAKE_EXE_LINKER_FLAGS \
    -UCMAKE_SHARED_LINKER_FLAGS \
    -UCMAKE_MODULE_LINKER_FLAGS \
    -DCMAKE_BUILD_TYPE="$build_type" \
    -DCMAKE_TOOLCHAIN_FILE="$source_dir/cmake/aarch64-toolchain.cmake" \
    -DPI_SYSROOT="$sysroot" \
    -DJUCE_DIR="$repo_root/src/juce" \
    -DHTTPLIB_DIR="$repo_root/src/cpp-httplib" \
    -DJUCE_ENABLE_MODULE_SOURCE_GROUPS=OFF
  cmake --build "$build_dir" --target HoustonTunerService --parallel "${JOBS:-8}"
  stage_binary "$output" "$repo_root/src/houston/plugins/tuner/bin/houston_tuner_service"
}

build_meter() {
  local source_dir="$repo_root/src/houston/plugins/meter"
  local build_dir="${METER_ARM64_BUILD_DIR:-$source_dir/build-arm64}"
  local output="$build_dir/bin/houston_meter_service"

  cmake -S "$source_dir" -B "$build_dir" -G Ninja \
    -UCMAKE_C_FLAGS \
    -UCMAKE_CXX_FLAGS \
    -UCMAKE_EXE_LINKER_FLAGS \
    -UCMAKE_SHARED_LINKER_FLAGS \
    -UCMAKE_MODULE_LINKER_FLAGS \
    -DCMAKE_BUILD_TYPE="$build_type" \
    -DCMAKE_TOOLCHAIN_FILE="$source_dir/cmake/aarch64-toolchain.cmake" \
    -DPI_SYSROOT="$sysroot" \
    -DARM_SYSROOT="$sysroot" \
    -DJUCE_DIR="$repo_root/src/juce" \
    -DHTTPLIB_DIR="$repo_root/src/cpp-httplib" \
    -DJUCE_ENABLE_MODULE_SOURCE_GROUPS=OFF
  cmake --build "$build_dir" --target HoustonMeterService --parallel "${JOBS:-8}"
  stage_binary "$output" "$source_dir/bin/houston_meter_service"
}

build_recorder() {
  local source_dir="$repo_root/src/groovebox/plugins/recorder8"
  local build_dir="${RECORDER8_BUILD_DIR:-$source_dir/build-arm64}"
  local build_output="$build_dir/recorder8_artefacts/$build_type/Standalone/recorder8"
  local staged_output="$repo_root/src/houston/plugins/recorder8/bin/recorder8"

  reset_stale_juceaide_cache "$build_dir"
  JUCE_SOURCE_DIR="$repo_root/src/juce" RECORDER8_BUILD_DIR="$build_dir" \
    "$source_dir/build.sh" arm64
  stage_binary "$build_output" "$staged_output"
}

build_sequencer() {
  local source_dir="$repo_root/src/groovebox/plugins/sequencer8"
  local build_dir="${SEQUENCER8_BUILD_DIR:-$source_dir/build-arm64}"

  reset_stale_juceaide_cache "$build_dir"
  JUCE_SOURCE_DIR="$repo_root/src/juce" SEQUENCER8_BUILD_DIR="$build_dir" \
    "$source_dir/build.sh" arm64
  printf 'Built sequencer8 at %s\n' \
    "${build_dir#"$repo_root"/}/sequencer8_artefacts/$build_type/Standalone/sequencer8"
}

build_spectrum() {
  ARTEMIS_ARM64_SYSROOT="$sysroot" JUCE_SOURCE_DIR="$repo_root/src/juce" \
    "$repo_root/src/waveforms/spectrum/build-aarch64.sh"
}

build_compressor() {
  ARTEMIS_ARM64_SYSROOT="$sysroot" JUCE_SOURCE_DIR="$repo_root/src/juce" \
    "$repo_root/src/waveforms/compressor/build-aarch64.sh"
}

if [[ "${1:-}" == "-i" || "${1:-}" == "--init" ]]; then
  (($# == 1)) || die "--init cannot be combined with plugin names"
  init_dependencies
  exit 0
fi
if [[ "${1:-}" == "-s" || "${1:-}" == "--sync" ]]; then
  (($# == 2)) || die "--sync requires exactly one <user>@<ip-or-hostname> target"
  sync_sysroot "$2"
  exit 0
fi

plugins=("$@")
if ((${#plugins[@]} == 0)); then
  plugins=(tuner meter recorder sequencer spectrum)
fi
if [[ "${plugins[0]:-}" == "-h" || "${plugins[0]:-}" == "--help" ]]; then
  ((${#plugins[@]} == 1)) || die "--help cannot be combined with plugin names"
  usage
  exit 0
fi

for plugin in "${plugins[@]}"; do
  require_cross_build_environment
  case "$plugin" in
    tuner) build_tuner ;;
    meter) build_meter ;;
    recorder) build_recorder ;;
    sequencer) build_sequencer ;;
    spectrum) build_spectrum ;;
    compressor) build_compressor ;;
    *) usage >&2; die "unknown plugin: $plugin" ;;
  esac
done
