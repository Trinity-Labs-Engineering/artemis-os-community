#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
INSTALL_PACKAGES="$REPO_ROOT/build/scripts/install_packages.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-install-packages-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
STUB_DIR="$WORK_DIR/bin"
CHROOT_LOG="$WORK_DIR/chroot.log"
KERNEL_RELEASE="6.12.47+rpt-rpi-2712"
mkdir -p "$STUB_DIR"

fail() {
  printf 'install_packages test failed: %s\n' "$*" >&2
  exit 1
}

assert_count() {
  local expected="$1"
  local pattern="$2"
  local file="$3"
  local actual

  actual="$(grep -c -- "$pattern" "$file" || true)"
  [ "$actual" -eq "$expected" ] ||
    fail "expected $expected occurrence(s) of '$pattern' in $file, found $actual"
}

assert_before() {
  local first_pattern="$1"
  local second_pattern="$2"
  local file="$3"
  local first_line second_line

  first_line="$(grep -n -m1 -- "$first_pattern" "$file" | cut -d: -f1)"
  second_line="$(grep -n -m1 -- "$second_pattern" "$file" | cut -d: -f1)"
  [ -n "$first_line" ] || fail "missing '$first_pattern' in $file"
  [ -n "$second_line" ] || fail "missing '$second_pattern' in $file"
  [ "$first_line" -lt "$second_line" ] ||
    fail "expected '$first_pattern' before '$second_pattern' in $file"
}

reset_fixture() {
  rm -rf "$ROOT_DIR"
  mkdir -p "$ROOT_DIR/tmp" "$ROOT_DIR/lib/modules/$KERNEL_RELEASE"
  : > "$CHROOT_LOG"
}

cat > "$STUB_DIR/id" <<'EOF_ID'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF_ID
chmod +x "$STUB_DIR/id"

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF_CHROOT'
#!/usr/bin/env bash
set -euo pipefail

root_dir="$1"
shift
command_name="$1"
shift
log_file="${ARTEMIS_TEST_CHROOT_LOG:?}"

case "$command_name" in
  apt-get)
    {
      printf 'apt-get'
      printf '\t%s' "$@"
      printf '\n'
    } >> "$log_file"
    ;;
  apt-cache)
    apt_cache_command="${1:-}"
    package="${2:-}"
    printf 'apt-cache\t%s\t%s\n' "$apt_cache_command" "$package" >> "$log_file"
    case "$apt_cache_command" in
      policy)
        case " ${ARTEMIS_TEST_AVAILABLE_PACKAGES:-} nodejs " in
          *" $package "*) candidate="1.0-test" ;;
          *) candidate="(none)" ;;
        esac
        printf '%s:\n  Installed: (none)\n  Candidate: %s\n' "$package" "$candidate"
        ;;
      show)
        printf 'Package: nodejs\nVersion: 1.0-test\n'
        if [ "${ARTEMIS_TEST_NODEJS_CONFLICTS_NPM:-0}" = 1 ]; then
          printf 'Provides: npm\nConflicts: npm\n'
        fi
        ;;
      *) exit 2 ;;
    esac
    ;;
  node)
    [ "${1:-}" = "-p" ]
    printf 'node-version\n' >> "$log_file"
    printf '%s\n' "${ARTEMIS_TEST_NODE_VERSION:-}"
    ;;
  /tmp/artemis-node-setup.sh)
    [ -x "$root_dir$command_name" ]
    printf 'node-hook\n' >> "$log_file"
    ;;
  /bin/sh)
    printf 'command-checks\n' >> "$log_file"
    [ "${ARTEMIS_TEST_COMMAND_CHECKS_FAIL:-0}" = "0" ]
    ;;
  *)
    printf 'unexpected\t%s' "$command_name" >> "$log_file"
    printf '\t%s' "$@" >> "$log_file"
    printf '\n' >> "$log_file"
    exit 1
    ;;
esac
EOF_CHROOT
chmod +x "$CHROOT_STUB"

NODE_SETUP_SCRIPT="$WORK_DIR/node-source.sh"
cat > "$NODE_SETUP_SCRIPT" <<'EOF_NODE'
#!/usr/bin/env sh
exit 0
EOF_NODE
chmod +x "$NODE_SETUP_SCRIPT"

run_install() {
  env \
    PATH="$STUB_DIR:$PATH" \
    ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
    ARTEMIS_TEST_CHROOT_LOG="$CHROOT_LOG" \
    "$@" \
    "$INSTALL_PACKAGES" "$ROOT_DIR"
}

reset_fixture
env -u ARTEMIS_APT_FULL_UPGRADE -u ARTEMIS_RT_KERNEL -u ARTEMIS_KERNEL_RELEASE \
  PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_TEST_CHROOT_LOG="$CHROOT_LOG" \
  ARTEMIS_TEST_AVAILABLE_PACKAGES="chromium-browser linux-headers-$KERNEL_RELEASE" \
  ARTEMIS_TEST_NODE_VERSION=20.19.1 \
  ARTEMIS_NODE_SETUP_SCRIPT="$NODE_SETUP_SCRIPT" \
  ARTEMIS_AUDIO_CODEC=pcm3060 \
  "$INSTALL_PACKAGES" "$ROOT_DIR"

assert_count 1 $'^node-hook$' "$CHROOT_LOG"
assert_count 1 $'^apt-get\tupdate$' "$CHROOT_LOG"
assert_count 0 $'^apt-get\tfull-upgrade\t' "$CHROOT_LOG"
assert_count 1 $'^apt-get\tinstall\t' "$CHROOT_LOG"
assert_count 1 $'^command-checks$' "$CHROOT_LOG"
assert_before '^node-hook$' $'^apt-get\tupdate$' "$CHROOT_LOG"
assert_before $'^apt-get\tupdate$' $'^apt-get\tinstall\t' "$CHROOT_LOG"
assert_count 1 $'^apt-cache\tpolicy\tchromium$' "$CHROOT_LOG"
assert_count 1 $'^apt-cache\tpolicy\tchromium-browser$' "$CHROOT_LOG"
assert_count 1 $'^apt-cache\tpolicy\tlinux-headers-rpi-2712$' "$CHROOT_LOG"
assert_count 1 $'^apt-cache\tpolicy\tlinux-headers-'"$KERNEL_RELEASE"'$' "$CHROOT_LOG"
assert_count 1 $'^apt-cache\tpolicy\tnodejs$' "$CHROOT_LOG"
assert_count 1 $'^apt-cache\tshow\tnodejs=1.0-test$' "$CHROOT_LOG"
[ ! -e "$ROOT_DIR/tmp/artemis-node-setup.sh" ] || fail "staged Node setup hook was not removed"

install_line="$(grep -m1 $'^apt-get\tinstall\t' "$CHROOT_LOG")"
installed_packages="$(printf '%s\n' "$install_line" | tr '\t' '\n' | sed '1,4d')"
duplicates="$(printf '%s\n' "$installed_packages" | sort | uniq -d)"
[ -z "$duplicates" ] || fail "primary apt install contains duplicate packages: $duplicates"

for required_package in \
  alsa-utils \
  libc6-dev \
  libjack-jackd2-dev \
  libsndfile1-dev \
  build-essential \
  device-tree-compiler \
  gir1.2-gtk-3.0 \
  gir1.2-gtklayershell-0.1 \
  gir1.2-vte-2.91 \
  python3-gi \
  wtype \
  xz-utils \
  "linux-headers-$KERNEL_RELEASE" \
  chromium-browser \
  nodejs \
  npm \
  plymouth \
  swaybg \
  python3-tk \
  xwayland
do
  printf '%s\n' "$installed_packages" | grep -qxF "$required_package" ||
    fail "primary apt install omitted $required_package"
done

for guitarix_build_package in \
  gperf \
  intltool \
  libavahi-client-dev \
  libboost-dev \
  libgtkmm-3.0-dev \
  liblilv-dev \
  liblo-dev \
  liblrdf0-dev \
  lv2-dev \
  pkg-config \
  sassc
do
  if printf '%s\n' "$installed_packages" | grep -qxF "$guitarix_build_package"; then
    fail "Guitarix-only build package remained in primary set: $guitarix_build_package"
  fi
done

[ "$(printf '%s\n' "$installed_packages" | grep -cxF kmod)" -eq 1 ] ||
  fail "codec/runtime package kmod was not deduplicated"

reset_fixture
run_install \
  ARTEMIS_APT_FULL_UPGRADE=0 \
  ARTEMIS_AUDIO_CODEC=none \
  ARTEMIS_RT_KERNEL=0 \
  ARTEMIS_TEST_AVAILABLE_PACKAGES=chromium \
  ARTEMIS_TEST_NODEJS_CONFLICTS_NPM=1 \
  ARTEMIS_TEST_NODE_VERSION=20.20.2 > "$WORK_DIR/bundled-npm.log"

install_line="$(grep -m1 $'^apt-get\tinstall\t' "$CHROOT_LOG")"
case "$install_line" in
  *$'\tnpm'|*$'\tnpm\t'*) fail "separate npm package was requested for a conflicting NodeSource-style nodejs package" ;;
esac
grep -qF 'selected nodejs package includes npm' "$WORK_DIR/bundled-npm.log" ||
  fail "bundled npm selection was not reported"

reset_fixture
run_install \
  ARTEMIS_APT_FULL_UPGRADE=1 \
  ARTEMIS_AUDIO_CODEC=none \
  ARTEMIS_RT_KERNEL=0 \
  ARTEMIS_TEST_AVAILABLE_PACKAGES=chromium \
  ARTEMIS_TEST_NODE_VERSION=22.12.0

assert_count 1 $'^apt-get\tupdate$' "$CHROOT_LOG"
assert_count 1 $'^apt-get\tfull-upgrade\t-y$' "$CHROOT_LOG"
assert_count 1 $'^apt-get\tinstall\t' "$CHROOT_LOG"
assert_before $'^apt-get\tupdate$' $'^apt-get\tfull-upgrade\t-y$' "$CHROOT_LOG"
assert_before $'^apt-get\tfull-upgrade\t-y$' $'^apt-get\tinstall\t' "$CHROOT_LOG"
install_line="$(grep -m1 $'^apt-get\tinstall\t' "$CHROOT_LOG")"
case "$install_line" in
  *$'\tbuild-essential'*|*$'\txz-utils'*)
    fail "codec build dependencies were installed for ARTEMIS_AUDIO_CODEC=none"
    ;;
esac
case "$install_line" in
  *$'\tdevice-tree-compiler'*) ;;
  *) fail "device-tree-compiler was omitted from the runtime package set" ;;
esac

reset_fixture
if run_install \
  ARTEMIS_APT_FULL_UPGRADE=yes \
  ARTEMIS_AUDIO_CODEC=none \
  ARTEMIS_TEST_AVAILABLE_PACKAGES=chromium \
  ARTEMIS_TEST_NODE_VERSION=22.12.0 >"$WORK_DIR/invalid-upgrade.log" 2>&1; then
  fail "invalid ARTEMIS_APT_FULL_UPGRADE value was accepted"
fi
grep -qF 'ARTEMIS_APT_FULL_UPGRADE must be 0 or 1' "$WORK_DIR/invalid-upgrade.log" ||
  fail "invalid full-upgrade value did not report the expected error"
[ ! -s "$CHROOT_LOG" ] || fail "invalid full-upgrade value reached the chroot"

reset_fixture
if run_install \
  ARTEMIS_APT_FULL_UPGRADE=0 \
  ARTEMIS_AUDIO_CODEC=none \
  ARTEMIS_RT_KERNEL=0 \
  ARTEMIS_TEST_AVAILABLE_PACKAGES=chromium \
  ARTEMIS_TEST_NODE_VERSION=20.18.9 >"$WORK_DIR/old-node.log" 2>&1; then
  fail "unsupported Node.js 20.18 was accepted"
fi
grep -qF 'Node.js 20.19+ or 22.12+ is required; found 20.18.9' "$WORK_DIR/old-node.log" ||
  fail "unsupported Node.js version did not report the expected error"

printf 'install_packages apt transaction and version policy tests passed\n'
