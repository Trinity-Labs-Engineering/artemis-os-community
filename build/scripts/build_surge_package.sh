#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'EOF'
Usage: build_surge_package.sh ROOT_DIR OUTPUT.deb

Builds the pinned Surge XT standalone target inside a mounted ARM64 Debian
rootfs and emits a reusable Debian package. The JUCE/Surge source and build tree
exist only below /data/artemis-build during compilation and are removed before
the image is finalized.
EOF
}

[ "${1:-}" != --help ] || { usage; exit 0; }
[ "$#" -eq 2 ] || { usage >&2; exit 2; }
require_root
require_cmd git
require_cmd rsync
require_cmd sha256sum

ROOT_DIR="$1"
OUTPUT_DEB="$2"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
SURGE_SOURCE="${ARTEMIS_SURGE_SOURCE:-$REPO_ROOT/src/groovebox/third_party/surge-xt}"
GROOVEBOX_SOURCE="${ARTEMIS_GROOVEBOX_SOURCE:-$REPO_ROOT/src/groovebox}"
EXPECTED_VERSION="${ARTEMIS_SURGE_VERSION:-1.3.4}"
PACKAGE_REVISION="${ARTEMIS_SURGE_PACKAGE_REVISION:-1}"
BUILD_PROFILE="${ARTEMIS_SURGE_BUILD_PROFILE:-artemis-cm5-cortex-a76}"
BUILD_JOBS="${ARTEMIS_SURGE_BUILD_JOBS:-8}"
BUILD_WORK_ROOT="${ARTEMIS_SURGE_BUILD_WORKDIR:-/data/artemis-build/surge-package}"
CLEAN_BUILD_DEPS="${ARTEMIS_SURGE_CLEAN_BUILD_DEPS:-1}"
SOURCE_DIR="$BUILD_WORK_ROOT/source"
BRIDGE_SOURCE_DIR="$BUILD_WORK_ROOT/groovebox-jack-source"
BUILD_DIR="$BUILD_WORK_ROOT/build"
PACKAGE_ROOT="$BUILD_WORK_ROOT/package-root"
CHROOT_OUTPUT="$BUILD_WORK_ROOT/artemis-surge-xt.deb"
CHROOT_SCRIPT=/tmp/artemis-build-surge-package.sh

[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"
[ -f "$SURGE_SOURCE/CMakeLists.txt" ] || die "Surge XT source is not initialised: $SURGE_SOURCE"
[ -f "$GROOVEBOX_SOURCE/native/groovebox_jack/CMakeLists.txt" ] || die "Groovebox JACK bridge source is missing"
case "$BUILD_WORK_ROOT" in /data/artemis-build/?*|/var/tmp/?*|/tmp/?*) ;; *) die "unsafe Surge build work directory: $BUILD_WORK_ROOT" ;; esac
case "$PACKAGE_REVISION" in ''|*[!0-9]*) die "invalid Surge package revision" ;; esac
case "$CLEAN_BUILD_DEPS" in 0|1) ;; *) die "ARTEMIS_SURGE_CLEAN_BUILD_DEPS must be 0 or 1" ;; esac

source_version="$(sed -n 's/^project(Surge VERSION \([^ ]*\).*/\1/p' "$SURGE_SOURCE/CMakeLists.txt" | head -n1)"
[ "$source_version" = "$EXPECTED_VERSION" ] || die "Surge XT source version is $source_version, expected $EXPECTED_VERSION"
source_commit="$(git -C "$SURGE_SOURCE" rev-parse HEAD)"
[ -z "$(git -C "$SURGE_SOURCE" status --porcelain --ignore-submodules=none)" ] || die "Surge XT source or nested submodules are dirty"
if [[ "$OUTPUT_DEB" != /* ]]; then OUTPUT_DEB="$(pwd -P)/$OUTPUT_DEB"; fi
mkdir -p "$(dirname "$OUTPUT_DEB")"

cleanup() { rm -rf "$ROOT_DIR$BUILD_WORK_ROOT" "$ROOT_DIR$CHROOT_SCRIPT"; }
trap cleanup EXIT

log "staging Surge XT source temporarily below $BUILD_WORK_ROOT"
rm -rf "$ROOT_DIR$BUILD_WORK_ROOT"
mkdir -p "$ROOT_DIR$SOURCE_DIR"
rsync -a --delete --delete-excluded \
  --exclude '.git' --exclude '.git/' --exclude 'build/' \
  --exclude 'doc/' --exclude 'resources/test-data/' \
  "$SURGE_SOURCE/" "$ROOT_DIR$SOURCE_DIR/"
mkdir -p "$ROOT_DIR$BRIDGE_SOURCE_DIR"
rsync -a --delete --exclude 'build*/' \
  "$GROOVEBOX_SOURCE/native/groovebox_jack/" "$ROOT_DIR$BRIDGE_SOURCE_DIR/"
cat > "$ROOT_DIR$SOURCE_DIR/VERSION_GIT_INFO" <<EOF
$EXPECTED_VERSION
artemis
$source_commit
EOF

cat > "$ROOT_DIR$CHROOT_SCRIPT" <<'CHROOT'
#!/usr/bin/env bash
set -euo pipefail
version="$1"; commit="$2"; revision="$3"; profile="$4"; jobs="$5"; work="$6"; clean_deps="$7"
source_dir="$work/source"; build_dir="$work/build"; bridge_source="$work/groovebox-jack-source"; bridge_build="$work/groovebox-jack-build"; package_root="$work/package-root"; output="$work/artemis-surge-xt.deb"
fail() { printf '[artemis-build] error: %s\n' "$*" >&2; exit 1; }
[ "$(dpkg --print-architecture)" = arm64 ] || fail "Surge package target must be arm64"

build_dependencies=(
  build-essential cmake dpkg-dev libasound2-dev libcairo2-dev libfontconfig1-dev
  libfreetype-dev libgl1-mesa-dev libjack-jackd2-dev libx11-dev
  libxcomposite-dev libxcursor-dev libxext-dev libxinerama-dev libxkbcommon-dev
  libxkbcommon-x11-dev libxrandr-dev libxcb-cursor-dev libxcb-keysyms1-dev
  libxcb-util-dev ninja-build pkg-config
)
before="$work/packages-before"
if [ "$clean_deps" = 1 ]; then
  dpkg-query -W -f='${binary:Package}\t${Status}\n' 2>/dev/null | awk '$NF == "installed" {print $1}' | sort -u > "$before"
fi
apt-get update
apt-get install --no-install-recommends -y "${build_dependencies[@]}"
[ -n "$jobs" ] || jobs=8
case "$jobs" in ''|*[!0-9]*) fail "invalid Surge build job count" ;; esac

# Surge 1.3.4's pluginval setup reads both the XT and FX targets during
# configuration. Keep FX configured, but build and package only XT's
# Standalone target below.
cmake -S "$source_dir" -B "$build_dir" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
  -DCMAKE_C_FLAGS_RELEASE='-O3 -DNDEBUG -mcpu=cortex-a76' \
  -DCMAKE_CXX_FLAGS_RELEASE='-O3 -DNDEBUG -mcpu=cortex-a76' \
  -DSURGE_BUILD_FX=ON -DSURGE_BUILD_LV2=OFF -DSURGE_BUILD_TESTRUNNER=OFF \
  -DSURGE_COPY_TO_PRODUCTS=OFF -DSURGE_SKIP_VST3=ON -DSURGE_SKIP_WERROR=ON
cmake --build "$build_dir" --parallel "$jobs" --target surge-xt_Standalone
cmake -S "$bridge_source" -B "$bridge_build" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE='-O3 -DNDEBUG -mcpu=cortex-a76' \
  -DGROOVEBOX_JACK_BUILD_TESTS=OFF
cmake --build "$bridge_build" --parallel "$jobs" --target groovebox-jack

binary="$(find "$build_dir" -type f -path '*/Standalone/Surge XT' -perm -111 -print -quit)"
[ -n "$binary" ] || fail "Surge standalone build did not produce an executable"
rm -rf "$package_root"
install -d -m 0755 "$package_root/usr/bin" "$package_root/usr/share/surge-xt" "$package_root/usr/share/doc/artemis-surge-xt" "$package_root/etc/artemis" "$package_root/DEBIAN"
install -m 0755 "$binary" "$package_root/usr/bin/surge-xt"
strip --strip-unneeded "$package_root/usr/bin/surge-xt"
install -m 0755 "$bridge_build/groovebox-jack" "$package_root/usr/bin/groovebox-jack"
strip --strip-unneeded "$package_root/usr/bin/groovebox-jack"
cp -a "$source_dir/resources/data/." "$package_root/usr/share/surge-xt/"
install -m 0644 "$source_dir/LICENSE" "$package_root/usr/share/doc/artemis-surge-xt/copyright"
package_version="${version}+artemis${revision}.g${commit:0:12}.${profile}"
installed_size="$(du -sk "$package_root" | awk '{print $1}')"
# dpkg-shlibdeps reads source-package metadata from debian/control. Surge does
# not ship Debian packaging, so provide the minimal temporary metadata needed
# to resolve runtime dependencies for this generated package.
install -d -m 0755 "$source_dir/debian"
cat > "$source_dir/debian/control" <<'EOF'
Source: artemis-surge-xt
Section: sound
Priority: optional
Maintainer: Trinity Labs Engineering
Standards-Version: 4.7.0

Package: artemis-surge-xt
Architecture: any
Description: Artemis Surge XT standalone synthesizer
 Temporary packaging metadata used to calculate runtime dependencies.
EOF
cd "$source_dir"
deps="$(dpkg-shlibdeps --ignore-missing-info --warnings=0 -O "$package_root/usr/bin/surge-xt" "$package_root/usr/bin/groovebox-jack" | sed -n 's/^shlibs:Depends=//p' | tail -n1)"
[ -n "$deps" ] || fail "could not determine Surge runtime dependencies"
cat > "$package_root/etc/artemis/surge-source-version" <<EOF
version=$version
commit=$commit
build_profile=$profile
install=deb
package_version=$package_version
EOF
cat > "$package_root/DEBIAN/control" <<EOF
Package: artemis-surge-xt
Version: $package_version
Section: sound
Priority: optional
Architecture: arm64
Maintainer: Trinity Labs Engineering
Depends: $deps
Provides: surge-xt
Conflicts: surge-xt
Replaces: surge-xt
Installed-Size: $installed_size
X-Artemis-Source-Version: $version
X-Artemis-Source-Commit: $commit
X-Artemis-Build-Profile: $profile
Description: Artemis ARM64 Surge XT standalone synthesizer
 Host-built standalone Surge XT, its runtime factory content, and Groovebox's
 JACK bridge. Build sources, including JUCE, are deliberately absent.
EOF
chmod 0644 "$package_root/DEBIAN/control" "$package_root/etc/artemis/surge-source-version"
dpkg-deb --root-owner-group --build "$package_root" "$output"

if [ "$clean_deps" = 1 ]; then
  after="$work/packages-after"
  dpkg-query -W -f='${binary:Package}\t${Status}\n' 2>/dev/null | awk '$NF == "installed" {print $1}' | sort -u > "$after"
  mapfile -t introduced < <(comm -13 "$before" "$after")
  [ "${#introduced[@]}" -eq 0 ] || apt-get purge -y "${introduced[@]}"
fi
CHROOT
chmod 0755 "$ROOT_DIR$CHROOT_SCRIPT"
"$CHROOT" "$ROOT_DIR" "$CHROOT_SCRIPT" "$EXPECTED_VERSION" "$source_commit" "$PACKAGE_REVISION" "$BUILD_PROFILE" "$BUILD_JOBS" "$BUILD_WORK_ROOT" "$CLEAN_BUILD_DEPS"

[ -s "$ROOT_DIR$CHROOT_OUTPUT" ] || die "Surge package build produced no package"
temp_output="${OUTPUT_DEB}.tmp.$$"
install -m 0644 "$ROOT_DIR$CHROOT_OUTPUT" "$temp_output"
sha="$(sha256sum "$temp_output" | awk '{print $1}')"
mv -f "$temp_output" "$OUTPUT_DEB"
printf '%s  %s\n' "$sha" "$(basename "$OUTPUT_DEB")" > "$OUTPUT_DEB.sha256"
log "built Surge XT package $OUTPUT_DEB ($sha)"
