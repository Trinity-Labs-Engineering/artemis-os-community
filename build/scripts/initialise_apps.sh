#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
  cat <<'USAGE'
Usage: initialise_apps.sh ROOT_DIR

Runs Launchpad, Artemis firmware helper, and Houston init commands inside the
mounted image as the image user.
USAGE
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

require_root

ROOT_DIR="$1"
CHROOT="${ARTEMIS_CHROOT_EXEC:-$SCRIPT_DIR/chroot_exec.sh}"
IMAGE_USER="${ARTEMIS_IMAGE_USER:-lite}"
IMAGE_HOME="/home/$IMAGE_USER"
ARTEMIS_DATA_ROOT="${ARTEMIS_DATA_ROOT:-/data/artemis}"

validate_user_name "$IMAGE_USER"
validate_abs_path "$ARTEMIS_DATA_ROOT"
[ -d "$ROOT_DIR" ] || die "root directory not found: $ROOT_DIR"

APP_INIT_CACHE_ROOT="/tmp/artemis-app-init-cache"
APP_INIT_CACHE_PERSIST=0
if command -v mountpoint >/dev/null 2>&1 &&
   mountpoint -q "$ROOT_DIR/run/artemis-build-cache/npm" &&
   mountpoint -q "$ROOT_DIR/run/artemis-build-cache/pip" &&
   mountpoint -q "$ROOT_DIR/run/artemis-build-cache/xdg"; then
  APP_INIT_CACHE_ROOT="/run/artemis-build-cache"
  APP_INIT_CACHE_PERSIST=1
fi
PREBUILT_UI_ASSETS=0
if [ -f "$ROOT_DIR/etc/artemis/app-assets/houston.manifest" ] &&
   [ -f "$ROOT_DIR/etc/artemis/app-assets/launchpad.manifest" ] &&
   [ -f "$ROOT_DIR/etc/artemis/app-assets/groovebox.manifest" ]; then
  PREBUILT_UI_ASSETS=1
fi
printf -v APP_INIT_CACHE_ROOT_Q '%q' "$APP_INIT_CACHE_ROOT"
CHROOT_SCRIPT="/tmp/artemis-initialise-apps.sh"

mkdir -p \
  "$ROOT_DIR$APP_INIT_CACHE_ROOT/npm" \
  "$ROOT_DIR$APP_INIT_CACHE_ROOT/pip" \
  "$ROOT_DIR$APP_INIT_CACHE_ROOT/xdg"

cat > "$ROOT_DIR$CHROOT_SCRIPT" <<'CHROOT_INIT'
#!/usr/bin/env bash
set -euo pipefail

CACHE_ROOT="${ARTEMIS_APP_INIT_CACHE_ROOT:-/tmp/artemis-app-init-cache}"
PERSIST_CACHE="${ARTEMIS_APP_INIT_CACHE_PERSIST:-0}"
if [ "$PERSIST_CACHE" != "1" ]; then
  rm -rf "$CACHE_ROOT"
fi
mkdir -p "$CACHE_ROOT/npm" "$CACHE_ROOT/pip" "$CACHE_ROOT/xdg"
cleanup() {
  if [ "$PERSIST_CACHE" != "1" ]; then
    rm -rf "$CACHE_ROOT"
  fi
}
trap cleanup EXIT

export ARTEMIS_HOME="$HOME"
export HOUSTON_DIR="$HOME/houston"
export LAUNCHPAD_DIR="$HOME/launchpad"
export ARTEMIS_FW_ROOT="$HOME/artemis-fw"
export GROOVEBOX_DIR="$HOME/groovebox"
export HOUSTON_ARTEMIS_FW_ROOT="$HOME/artemis-fw"
export LAUNCHPAD_ARTEMIS_FW_ROOT="$HOME/artemis-fw"
export ARTEMIS_SKIP_SYSTEM_DEPS=1
export ARTEMIS_SKIP_UI_BUILD="${ARTEMIS_PREBUILT_UI_ASSETS:-0}"
export ARTEMIS_SKIP_PIP_UPGRADE=1
export XDG_CACHE_HOME="$CACHE_ROOT/xdg"
export NPM_CONFIG_CACHE="$CACHE_ROOT/npm"
export npm_config_cache="$CACHE_ROOT/npm"
export NPM_CONFIG_AUDIT=false
export npm_config_audit=false
export NPM_CONFIG_FUND=false
export npm_config_fund=false
export NPM_CONFIG_PREFER_OFFLINE=true
export npm_config_prefer_offline=true
export NPM_CONFIG_UPDATE_NOTIFIER=false
export npm_config_update_notifier=false
export PIP_CACHE_DIR="$CACHE_ROOT/pip"
export PIP_DISABLE_PIP_VERSION_CHECK=1

cd "$HOME/launchpad"
./main.sh init

cd "$HOME/artemis-fw"
./main.sh init

cd "$HOME/houston"
./main.sh init

if [ "${ARTEMIS_PREBUILT_UI_ASSETS:-0}" != "1" ]; then
  cd "$HOME/groovebox"
  ./main.sh build
fi

if [ "${ARTEMIS_KEEP_UI_BUILD_DEPS:-0}" != "1" ]; then
  rm -rf "$HOME/launchpad/ui/node_modules" "$HOME/houston/ui/node_modules" "$HOME/groovebox/ui/node_modules"
fi
CHROOT_INIT
chmod 0755 "$ROOT_DIR$CHROOT_SCRIPT"

log "initialising Launchpad, artemis-fw, Houston, and Groovebox UI"
"$CHROOT" "$ROOT_DIR" chown "$IMAGE_USER:$IMAGE_USER" "$CHROOT_SCRIPT"
cache_chown_paths=("$APP_INIT_CACHE_ROOT/pip" "$APP_INIT_CACHE_ROOT/xdg")
if [ "$PREBUILT_UI_ASSETS" != "1" ]; then
  cache_chown_paths+=("$APP_INIT_CACHE_ROOT/npm")
fi
"$CHROOT" "$ROOT_DIR" chown -R "$IMAGE_USER:$IMAGE_USER" "${cache_chown_paths[@]}"
"$CHROOT" "$ROOT_DIR" su - "$IMAGE_USER" -c \
  "ARTEMIS_APP_INIT_CACHE_ROOT=$APP_INIT_CACHE_ROOT_Q ARTEMIS_APP_INIT_CACHE_PERSIST=$APP_INIT_CACHE_PERSIST ARTEMIS_PREBUILT_UI_ASSETS=$PREBUILT_UI_ASSETS $CHROOT_SCRIPT"
rm -f "$ROOT_DIR$CHROOT_SCRIPT"

# Ship the target-native helper in the immutable system payload.
"$CHROOT" "$ROOT_DIR" install -D -m 0755 "$IMAGE_HOME/houston/bin/build/houston-capture" /usr/local/libexec/houston-capture
"$CHROOT" "$ROOT_DIR" /usr/local/libexec/houston-capture --version

"$CHROOT" "$ROOT_DIR" test -f "$IMAGE_HOME/launchpad/ui/dist/index.html"
"$CHROOT" "$ROOT_DIR" test -f "$IMAGE_HOME/houston/ui/dist/index.html"
"$CHROOT" "$ROOT_DIR" test -f "$IMAGE_HOME/groovebox/ui/dist/index.html"
"$CHROOT" "$ROOT_DIR" test -x "$IMAGE_HOME/artemis-fw/venv/bin/python"

log "application initialization complete"
