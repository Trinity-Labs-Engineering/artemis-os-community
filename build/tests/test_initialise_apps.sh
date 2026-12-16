#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
INITIALISE_APPS="$REPO_ROOT/build/scripts/initialise_apps.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-initialise-apps-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

ROOT_DIR="$WORK_DIR/root"
STUB_DIR="$WORK_DIR/bin"
CHROOT_LOG="$WORK_DIR/chroot.log"
mkdir -p \
  "$ROOT_DIR/run/artemis-build-cache/npm" \
  "$ROOT_DIR/run/artemis-build-cache/pip" \
  "$ROOT_DIR/run/artemis-build-cache/xdg" \
  "$ROOT_DIR/etc/artemis/app-assets" \
  "$ROOT_DIR/home/tester/launchpad/ui/dist" \
  "$ROOT_DIR/home/tester/houston/ui/dist" \
  "$ROOT_DIR/home/tester/groovebox/ui/dist" \
  "$ROOT_DIR/home/tester/artemis-fw/venv/bin" \
  "$ROOT_DIR/tmp" \
  "$STUB_DIR"

touch \
  "$ROOT_DIR/etc/artemis/app-assets/houston.manifest" \
  "$ROOT_DIR/etc/artemis/app-assets/launchpad.manifest" \
  "$ROOT_DIR/etc/artemis/app-assets/groovebox.manifest"
printf 'launchpad\n' > "$ROOT_DIR/home/tester/launchpad/ui/dist/index.html"
printf 'houston\n' > "$ROOT_DIR/home/tester/houston/ui/dist/index.html"
printf 'groovebox\n' > "$ROOT_DIR/home/tester/groovebox/ui/dist/index.html"
printf '#!/usr/bin/env sh\n' > "$ROOT_DIR/home/tester/artemis-fw/venv/bin/python"
chmod +x "$ROOT_DIR/home/tester/artemis-fw/venv/bin/python"
printf 'keep me\n' > "$ROOT_DIR/run/artemis-build-cache/npm/sentinel"

cat > "$STUB_DIR/id" <<'EOF_ID'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF_ID
cat > "$STUB_DIR/mountpoint" <<'EOF_MOUNTPOINT'
#!/usr/bin/env sh
[ "${1:-}" = "-q" ] || exit 2
case "${2:-}" in
  */run/artemis-build-cache/npm|*/run/artemis-build-cache/pip|*/run/artemis-build-cache/xdg) exit 0 ;;
  *) exit 1 ;;
esac
EOF_MOUNTPOINT
chmod +x "$STUB_DIR/id" "$STUB_DIR/mountpoint"

CHROOT_STUB="$WORK_DIR/chroot_exec.sh"
cat > "$CHROOT_STUB" <<'EOF_CHROOT'
#!/usr/bin/env bash
set -euo pipefail
root_dir="$1"
shift
printf '%s\n' "$*" >> "${ARTEMIS_TEST_CHROOT_LOG:?}"
case "${1:-}" in
  chown)
    exit 0
    ;;
  su)
    mkdir -p "$root_dir/home/tester/houston/bin/build"
    printf '#!/bin/sh\n[ "$1" = "--version" ]\n' > "$root_dir/home/tester/houston/bin/build/houston-capture"
    grep -qF 'export ARTEMIS_SKIP_UI_BUILD="${ARTEMIS_PREBUILT_UI_ASSETS:-0}"' \
      "$root_dir/tmp/artemis-initialise-apps.sh"
    grep -qF 'export ARTEMIS_SKIP_PIP_UPGRADE=1' \
      "$root_dir/tmp/artemis-initialise-apps.sh"
    case "$*" in
      *ARTEMIS_APP_INIT_CACHE_PERSIST=1*ARTEMIS_PREBUILT_UI_ASSETS=1*) ;;
      *) exit 1 ;;
    esac
    ;;
  install)
    install -D -m 0755 "$root_dir$5" "$root_dir$6"
    ;;
  /usr/local/libexec/houston-capture)
    "$root_dir$1" "$2"
    ;;
  test)
    operator="$2"
    target="$3"
    test "$operator" "$root_dir$target"
    ;;
  *)
    exit 1
    ;;
esac
EOF_CHROOT
chmod +x "$CHROOT_STUB"

PATH="$STUB_DIR:$PATH" \
  ARTEMIS_CHROOT_EXEC="$CHROOT_STUB" \
  ARTEMIS_TEST_CHROOT_LOG="$CHROOT_LOG" \
  ARTEMIS_IMAGE_USER=tester \
  "$INITIALISE_APPS" "$ROOT_DIR"

grep -qF 'ARTEMIS_APP_INIT_CACHE_PERSIST=1' "$CHROOT_LOG"
grep -qF 'ARTEMIS_PREBUILT_UI_ASSETS=1' "$CHROOT_LOG"
if grep -E '^chown .*artemis-build-cache/npm' "$CHROOT_LOG" >/dev/null; then
  printf 'prebuilt initialization unexpectedly changed host npm cache ownership\n' >&2
  exit 1
fi
grep -qF 'keep me' "$ROOT_DIR/run/artemis-build-cache/npm/sentinel"
[ ! -e "$ROOT_DIR/tmp/artemis-initialise-apps.sh" ] || {
  printf 'initialise_apps test failed: temporary chroot script was retained\n' >&2
  exit 1
}

printf 'initialise_apps prebuilt UI and persistent cache test passed\n'
