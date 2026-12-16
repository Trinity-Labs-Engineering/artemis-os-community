#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
PREPARE_APP_ASSETS="$REPO_ROOT/build/scripts/prepare_app_assets.sh"

WORK_DIR="$(mktemp -d /tmp/artemis-prepare-app-assets-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

FIXTURE_REPO="$WORK_DIR/repo"
HOUSTON_UI="$FIXTURE_REPO/src/houston/ui"
HOUSTON_MODELS="$FIXTURE_REPO/src/houston/models/objects/base/lib/pytarix/models"
HOUSTON_FW_STATES="$FIXTURE_REPO/src/houston/models/objects/base/lib/fw_states"
LAUNCHPAD_UI="$FIXTURE_REPO/src/launchpad/ui"
GROOVEBOX_UI="$FIXTURE_REPO/src/groovebox/ui"
mkdir -p "$FIXTURE_REPO/src/i18n" "$FIXTURE_REPO/release-note-images"
ONSCREEN_KEYBOARD="$FIXTURE_REPO/src/onscreen-keyboard"
WAVEFORMS="$FIXTURE_REPO/src/waveforms"
STUB_DIR="$WORK_DIR/bin"
CACHE_DIR="$WORK_DIR/cache"
NPM_LOG="$WORK_DIR/npm.log"

mkdir -p \
  "$HOUSTON_UI/src" \
  "$HOUSTON_UI/node_modules" \
  "$HOUSTON_UI/dist" \
  "$HOUSTON_MODELS/pedals/lib" \
  "$HOUSTON_FW_STATES" \
  "$LAUNCHPAD_UI/src" \
  "$LAUNCHPAD_UI/node_modules" \
  "$LAUNCHPAD_UI/dist" \
  "$GROOVEBOX_UI/src" \
  "$GROOVEBOX_UI/node_modules" \
  "$GROOVEBOX_UI/dist" \
  "$ONSCREEN_KEYBOARD/src" \
  "$WAVEFORMS/src" \
  "$STUB_DIR"

printf '%s\n' '{"name":"houston-fixture","scripts":{"build":"fixture"}}' > "$HOUSTON_UI/package.json"
printf '%s\n' '{"name":"houston-fixture","lockfileVersion":3}' > "$HOUSTON_UI/package-lock.json"
printf '%s\n' 'houston source v1' > "$HOUSTON_UI/src/main.tsx"
printf '%s\n' 'houston generated dependency sentinel' > "$HOUSTON_UI/node_modules/keep.txt"
printf '%s\n' 'houston generated dist sentinel' > "$HOUSTON_UI/dist/keep.txt"
printf '%s\n' '{"name":"Amp v1"}' > "$HOUSTON_MODELS/pedals/lib/Amp.json"
printf '%s\n' '{"routes":"v1"}' > "$HOUSTON_FW_STATES/mapping.json"

printf '%s\n' '{"name":"launchpad-fixture","scripts":{"build":"fixture"}}' > "$LAUNCHPAD_UI/package.json"
printf '%s\n' '{"name":"launchpad-fixture","lockfileVersion":3}' > "$LAUNCHPAD_UI/package-lock.json"
printf '%s\n' 'launchpad source v1' > "$LAUNCHPAD_UI/src/main.tsx"
printf '%s\n' 'shared release dialog' > "$LAUNCHPAD_UI/src/ReleaseNotesDialog.tsx"
printf '%s\n' 'shared release styling' > "$LAUNCHPAD_UI/src/releaseNotesDialog.css"
printf '%s\n' 'screenshot fixture' > "$FIXTURE_REPO/release-note-images/preview.png"
printf '%s\n' 'launchpad generated dependency sentinel' > "$LAUNCHPAD_UI/node_modules/keep.txt"
printf '%s\n' 'launchpad generated dist sentinel' > "$LAUNCHPAD_UI/dist/keep.txt"

printf '%s\n' '{"name":"groovebox-fixture","scripts":{"build":"fixture"}}' > "$GROOVEBOX_UI/package.json"
printf '%s\n' '{"name":"groovebox-fixture","lockfileVersion":3}' > "$GROOVEBOX_UI/package-lock.json"
printf '%s\n' 'groovebox source v1' > "$GROOVEBOX_UI/src/main.tsx"
printf '%s\n' 'groovebox generated dependency sentinel' > "$GROOVEBOX_UI/node_modules/keep.txt"
printf '%s\n' 'groovebox generated dist sentinel' > "$GROOVEBOX_UI/dist/keep.txt"

printf '%s\n' '{"name":"@artemis-os/on-screen-keyboard","version":"1.0.0"}' > "$ONSCREEN_KEYBOARD/package.json"
printf '%s\n' 'keyboard source v1' > "$ONSCREEN_KEYBOARD/src/index.ts"
printf '%s\n' '{"name":"@artemis-os/waveforms","version":"1.0.0"}' > "$WAVEFORMS/package.json"
printf '%s\n' 'waveforms source v1' > "$WAVEFORMS/src/index.ts"

cat > "$STUB_DIR/node" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [ "${1:-}" = "--version" ]; then
  printf '%s\n' "${STUB_NODE_VERSION:-v22.12.0}"
  exit 0
fi
printf 'unexpected node arguments: %s\n' "$*" >&2
exit 90
EOF
chmod +x "$STUB_DIR/node"

cat > "$STUB_DIR/npm" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

if [ "${1:-}" = "--version" ]; then
  printf '%s\n' "${STUB_NPM_VERSION:-10.9.0}"
  exit 0
fi

[ "${1:-}" = "--prefix" ] || { printf 'missing npm --prefix\n' >&2; exit 91; }
prefix="$2"
shift 2
app="$(basename "$(dirname "$prefix")")"
[ "$app" = houston ] || [ "$app" = launchpad ] || [ "$app" = groovebox ] || {
  printf 'unexpected staged app path: %s\n' "$prefix" >&2
  exit 92
}
[ "${NPM_CONFIG_CACHE:-}" = "${EXPECTED_NPM_CACHE:-}" ] || {
  printf 'unexpected npm cache: %s\n' "${NPM_CONFIG_CACHE:-}" >&2
  exit 93
}
[ "${npm_config_cache:-}" = "${EXPECTED_NPM_CACHE:-}" ] || exit 94
mkdir -p "$NPM_CONFIG_CACHE"
touch "$NPM_CONFIG_CACHE/stub-cache-used"

case "${1:-}" in
  ci)
    shift
    found_prefer=0
    found_audit=0
    found_fund=0
    for arg in "$@"; do
      case "$arg" in
        --prefer-offline) found_prefer=1 ;;
        --no-audit) found_audit=1 ;;
        --no-fund) found_fund=1 ;;
      esac
    done
    [ "$found_prefer:$found_audit:$found_fund" = 1:1:1 ] || {
      printf 'npm ci cache/network flags are incomplete\n' >&2
      exit 95
    }
    mkdir -p "$prefix/node_modules"
    printf 'staged dependency\n' > "$prefix/node_modules/stub.txt"
    printf 'ci:%s\n' "$app" >> "$NPM_STUB_LOG"
    ;;
  run)
    if [ "${2:-}" = build:webkiosk-osk ]; then
      [ "$app" = launchpad ] || exit 96
      [ -f "$prefix/node_modules/stub.txt" ] || exit 97
      extension="$prefix/../webkiosk/dismiss_extension"
      mkdir -p "$extension"
      keyboard_sha="$(sha256sum "$prefix/../../onscreen-keyboard/src/index.ts" | awk '{ print $1 }')"
      printf 'keyboard js %s\n' "$keyboard_sha" > "$extension/onscreen-keyboard.js"
      printf 'keyboard css %s\n' "$keyboard_sha" > "$extension/onscreen-keyboard.css"
      printf 'keyboard:launchpad\n' >> "$NPM_STUB_LOG"
      exit 0
    fi
    [ "${2:-}" = build ] || { printf 'unexpected npm run target\n' >&2; exit 96; }
    [ -f "$prefix/node_modules/stub.txt" ] || {
      printf 'build ran before npm ci\n' >&2
      exit 97
    }
    if [ "$app" != groovebox ]; then
      [ -f "$prefix/../../../release-note-images/preview.png" ] || exit 98
      [ -f "$prefix/../../launchpad/ui/src/ReleaseNotesDialog.tsx" ] || exit 98
      [ -f "$prefix/../../launchpad/ui/src/releaseNotesDialog.css" ] || exit 98
    fi
    mkdir -p "$prefix/dist/assets"
    source_sha="$(sha256sum "$prefix/src/main.tsx" | awk '{ print $1 }')"
    if [ "$app" = houston ]; then
      [ -f "$prefix/../../onscreen-keyboard/src/index.ts" ] || {
        printf 'shared on-screen keyboard source was not staged for Houston\n' >&2
        exit 98
      }
      [ -L "$prefix/../../onscreen-keyboard/node_modules" ] || {
        printf 'shared on-screen keyboard dependencies were not linked for Houston\n' >&2
        exit 98
      }
      [ -f "$prefix/../../waveforms/src/index.ts" ] || {
        printf 'shared waveforms source was not staged for Houston\n' >&2
        exit 98
      }
      [ -L "$prefix/../../waveforms/node_modules" ] || {
        printf 'shared waveforms dependencies were not linked for Houston\n' >&2
        exit 98
      }
      [ "$(readlink -f "$prefix/../../waveforms/node_modules")" = "$(readlink -f "$prefix/node_modules")" ] || {
        printf 'shared waveforms dependencies do not point to Houston\n' >&2
        exit 98
      }
      model="$prefix/../models/objects/base/lib/pytarix/models/pedals/lib/Amp.json"
      [ -f "$model" ] || { printf 'Houston model input was not staged\n' >&2; exit 98; }
      model_sha="$(sha256sum "$model" | awk '{ print $1 }')"
      mapping="$prefix/../models/objects/base/lib/fw_states/mapping.json"
      [ -f "$mapping" ] || { printf 'Houston firmware-state input was not staged\n' >&2; exit 98; }
      mapping_sha="$(sha256sum "$mapping" | awk '{ print $1 }')"
    elif [ "$app" = launchpad ]; then
      [ -f "$prefix/../../onscreen-keyboard/src/index.ts" ] || {
        printf 'shared on-screen keyboard source was not staged for Launchpad\n' >&2
        exit 98
      }
      [ -L "$prefix/../../onscreen-keyboard/node_modules" ] || {
        printf 'shared on-screen keyboard dependencies were not linked for Launchpad\n' >&2
        exit 98
      }
      model_sha=none
      mapping_sha=none
    else
      [ -f "$prefix/../../waveforms/src/index.ts" ] || {
        printf 'shared waveforms source was not staged for Groovebox\n' >&2
        exit 98
      }
      [ -L "$prefix/../../waveforms/node_modules" ] || {
        printf 'shared waveforms dependencies were not linked for Groovebox\n' >&2
        exit 98
      }
      [ "$(readlink -f "$prefix/../../waveforms/node_modules")" = "$(readlink -f "$prefix/node_modules")" ] || {
        printf 'shared waveforms dependencies do not point to Groovebox\n' >&2
        exit 98
      }
      model_sha=none
      mapping_sha=none
    fi
    printf '<html>%s:%s:%s:%s</html>\n' "$app" "$source_sha" "$model_sha" "$mapping_sha" > "$prefix/dist/index.html"
    printf 'asset for %s\n' "$app" > "$prefix/dist/assets/app.js"
    printf 'build:%s\n' "$app" >> "$NPM_STUB_LOG"
    ;;
  *)
    printf 'unexpected npm command: %s\n' "$*" >&2
    exit 99
    ;;
esac
EOF
chmod +x "$STUB_DIR/npm"

source_snapshot() {
  find "$FIXTURE_REPO/src" -type f -print0 |
    sort -z |
    xargs -0 sha256sum |
    sha256sum |
    awk '{ print $1 }'
}

manifest_value() {
  local manifest="$1"
  local key="$2"
  awk -F= -v key="$key" '$1 == key { sub(/^[^=]*=/, ""); print; exit }' "$manifest"
}

run_prepare() {
  local mode="$1"
  local node_version="$2"
  local output="$3"
  local cache_dir="${4:-$CACHE_DIR}"

  PATH="$STUB_DIR:$PATH" \
  ARTEMIS_REPO_ROOT="$FIXTURE_REPO" \
  ARTEMIS_BUILD_CACHE_DIR="$cache_dir" \
  ARTEMIS_APP_BUILD_MODE="$mode" \
  STUB_NODE_VERSION="$node_version" \
  STUB_NPM_VERSION=10.9.0 \
  EXPECTED_NPM_CACHE="$cache_dir/npm" \
  NPM_STUB_LOG="$NPM_LOG" \
    "$PREPARE_APP_ASSETS" "$output"
}

assert_manifest() {
  local manifest="$1"
  local app="$2"

  if [ "$app" = launchpad ]; then
    [ "$(wc -l < "$manifest")" -eq 8 ]
    for suffix in js css; do
      [[ "$(manifest_value "$manifest" "webkiosk_osk_${suffix}_sha256")" =~ ^[0-9a-f]{64}$ ]]
    done
  else
    [ "$(wc -l < "$manifest")" -eq 6 ]
  fi
  [ "$(manifest_value "$manifest" format)" = artemis-app-assets-v1 ]
  [ "$(manifest_value "$manifest" app)" = "$app" ]
  [[ "$(manifest_value "$manifest" input_sha256)" =~ ^[0-9a-f]{64}$ ]]
  [[ "$(manifest_value "$manifest" dist_sha256)" =~ ^[0-9a-f]{64}$ ]]
  [ "$(manifest_value "$manifest" node_version)" = 22.12.0 ]
  [ "$(manifest_value "$manifest" npm_version)" = 10.9.0 ]
}

before_snapshot="$(source_snapshot)"
OUTPUT_ONE="$WORK_DIR/output-one"
run_prepare host v22.12.0 "$OUTPUT_ONE"

[ -f "$OUTPUT_ONE/houston/dist/index.html" ]
[ -f "$OUTPUT_ONE/launchpad/dist/index.html" ]
[ -s "$OUTPUT_ONE/launchpad/webkiosk/onscreen-keyboard.js" ]
[ -s "$OUTPUT_ONE/launchpad/webkiosk/onscreen-keyboard.css" ]
grep -qxF 'keyboard:launchpad' "$NPM_LOG"
[ -f "$OUTPUT_ONE/groovebox/dist/index.html" ]
assert_manifest "$OUTPUT_ONE/houston/manifest.env" houston
assert_manifest "$OUTPUT_ONE/launchpad/manifest.env" launchpad
assert_manifest "$OUTPUT_ONE/groovebox/manifest.env" groovebox
[ ! -e "$OUTPUT_ONE/manifest.env" ]
[ ! -e "$OUTPUT_ONE/houston/node_modules" ]
[ ! -e "$OUTPUT_ONE/launchpad/node_modules" ]
[ ! -e "$OUTPUT_ONE/groovebox/node_modules" ]
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 3 ]
[ "$(grep -c '^build:' "$NPM_LOG")" -eq 3 ]
[ -f "$CACHE_DIR/npm/stub-cache-used" ]
[ "$(source_snapshot)" = "$before_snapshot" ]
[ "$(<"$HOUSTON_UI/node_modules/keep.txt")" = 'houston generated dependency sentinel' ]
[ "$(<"$HOUSTON_UI/dist/keep.txt")" = 'houston generated dist sentinel' ]

OLD_HOUSTON_INPUT="$(manifest_value "$OUTPUT_ONE/houston/manifest.env" input_sha256)"
OLD_LAUNCHPAD_INPUT="$(manifest_value "$OUTPUT_ONE/launchpad/manifest.env" input_sha256)"
OLD_GROOVEBOX_INPUT="$(manifest_value "$OUTPUT_ONE/groovebox/manifest.env" input_sha256)"

: > "$NPM_LOG"
OUTPUT_TWO="$WORK_DIR/output-two"
run_prepare auto v20.18.9 "$OUTPUT_TWO"
[ ! -s "$NPM_LOG" ]
diff -r "$OUTPUT_ONE" "$OUTPUT_TWO"

printf '%s\n' '{"name":"Amp v2"}' > "$HOUSTON_MODELS/pedals/lib/Amp.json"
OUTPUT_FALLBACK="$WORK_DIR/output-fallback"
set +e
run_prepare auto v20.18.9 "$OUTPUT_FALLBACK"
fallback_status=$?
set -e
[ "$fallback_status" -eq 20 ]
[ ! -e "$OUTPUT_FALLBACK" ]
[ ! -s "$NPM_LOG" ]

OUTPUT_THREE="$WORK_DIR/output-three"
run_prepare host v22.12.0 "$OUTPUT_THREE"
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 1 ]
[ "$(grep -c '^build:' "$NPM_LOG")" -eq 1 ]
grep -qxF 'ci:houston' "$NPM_LOG"
grep -qxF 'build:houston' "$NPM_LOG"
NEW_HOUSTON_INPUT="$(manifest_value "$OUTPUT_THREE/houston/manifest.env" input_sha256)"
[ "$NEW_HOUSTON_INPUT" != "$OLD_HOUSTON_INPUT" ]
[ "$(manifest_value "$OUTPUT_THREE/launchpad/manifest.env" input_sha256)" = "$OLD_LAUNCHPAD_INPUT" ]
[ "$(manifest_value "$OUTPUT_THREE/groovebox/manifest.env" input_sha256)" = "$OLD_GROOVEBOX_INPUT" ]

: > "$NPM_LOG"
printf '%s\n' '{"routes":"v2"}' > "$HOUSTON_FW_STATES/mapping.json"
OUTPUT_FOUR="$WORK_DIR/output-four"
run_prepare host v22.12.0 "$OUTPUT_FOUR"
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 1 ]
[ "$(grep -c '^build:' "$NPM_LOG")" -eq 1 ]
grep -qxF 'ci:houston' "$NPM_LOG"
grep -qxF 'build:houston' "$NPM_LOG"
[ "$(manifest_value "$OUTPUT_FOUR/houston/manifest.env" input_sha256)" != "$NEW_HOUSTON_INPUT" ]
[ "$(manifest_value "$OUTPUT_FOUR/launchpad/manifest.env" input_sha256)" = "$OLD_LAUNCHPAD_INPUT" ]
[ "$(manifest_value "$OUTPUT_FOUR/groovebox/manifest.env" input_sha256)" = "$OLD_GROOVEBOX_INPUT" ]

printf 'stale output\n' > "$OUTPUT_THREE/stale.txt"
: > "$NPM_LOG"
run_prepare auto v20.18.9 "$OUTPUT_THREE"
[ ! -e "$OUTPUT_THREE/stale.txt" ]
[ ! -s "$NPM_LOG" ]

LAUNCHPAD_CACHE_ENTRY="$CACHE_DIR/app-assets/launchpad/$OLD_LAUNCHPAD_INPUT"
printf 'corrupted cache\n' > "$LAUNCHPAD_CACHE_ENTRY/dist/index.html"
OUTPUT_CORRUPT="$WORK_DIR/output-corrupt"
set +e
run_prepare auto v20.18.9 "$OUTPUT_CORRUPT"
corrupt_status=$?
set -e
[ "$corrupt_status" -eq 20 ]
[ ! -e "$OUTPUT_CORRUPT" ]

: > "$NPM_LOG"
run_prepare host v22.12.0 "$OUTPUT_CORRUPT"
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 1 ]
[ "$(grep -c '^build:' "$NPM_LOG")" -eq 1 ]
grep -qxF 'ci:launchpad' "$NPM_LOG"
grep -qxF 'build:launchpad' "$NPM_LOG"
assert_manifest "$OUTPUT_CORRUPT/launchpad/manifest.env" launchpad

# A cache hit must include the keyboard as well as the main UI. A corrupted
# keyboard must be rebuilt on the host, never deferred until the device boots.
: > "$NPM_LOG"
printf 'corrupt keyboard\n' > "$LAUNCHPAD_CACHE_ENTRY/webkiosk/onscreen-keyboard.js"
OUTPUT_KEYBOARD_CORRUPT="$WORK_DIR/output-keyboard-corrupt"
run_prepare host v22.12.0 "$OUTPUT_KEYBOARD_CORRUPT"
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 1 ]
grep -qxF 'keyboard:launchpad' "$NPM_LOG"
diff "$OUTPUT_CORRUPT/launchpad/webkiosk/onscreen-keyboard.js" \
  "$OUTPUT_KEYBOARD_CORRUPT/launchpad/webkiosk/onscreen-keyboard.js"

# Old cache entries with only dist are invalid even when that dist is intact.
: > "$NPM_LOG"
rm "$LAUNCHPAD_CACHE_ENTRY/webkiosk/onscreen-keyboard.css"
run_prepare host v22.12.0 "$OUTPUT_KEYBOARD_CORRUPT"
grep -qxF 'keyboard:launchpad' "$NPM_LOG"
[ -s "$OUTPUT_KEYBOARD_CORRUPT/launchpad/webkiosk/onscreen-keyboard.css" ]

: > "$NPM_LOG"
PRE_KEYBOARD_HOUSTON_INPUT="$(manifest_value "$OUTPUT_FOUR/houston/manifest.env" input_sha256)"
PRE_KEYBOARD_LAUNCHPAD_INPUT="$(manifest_value "$OUTPUT_FOUR/launchpad/manifest.env" input_sha256)"
PRE_KEYBOARD_GROOVEBOX_INPUT="$(manifest_value "$OUTPUT_FOUR/groovebox/manifest.env" input_sha256)"
printf '%s\n' 'keyboard source v2' > "$ONSCREEN_KEYBOARD/src/index.ts"
OUTPUT_KEYBOARD_CHANGE="$WORK_DIR/output-keyboard-change"
run_prepare host v22.12.0 "$OUTPUT_KEYBOARD_CHANGE"
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 2 ]
[ "$(grep -c '^build:' "$NPM_LOG")" -eq 2 ]
grep -qxF 'ci:houston' "$NPM_LOG"
grep -qxF 'build:houston' "$NPM_LOG"
grep -qxF 'ci:launchpad' "$NPM_LOG"
grep -qxF 'build:launchpad' "$NPM_LOG"
[ "$(manifest_value "$OUTPUT_KEYBOARD_CHANGE/houston/manifest.env" input_sha256)" != "$PRE_KEYBOARD_HOUSTON_INPUT" ]
[ "$(manifest_value "$OUTPUT_KEYBOARD_CHANGE/launchpad/manifest.env" input_sha256)" != "$PRE_KEYBOARD_LAUNCHPAD_INPUT" ]
[ "$(manifest_value "$OUTPUT_KEYBOARD_CHANGE/groovebox/manifest.env" input_sha256)" = "$PRE_KEYBOARD_GROOVEBOX_INPUT" ]

: > "$NPM_LOG"
PRE_WAVEFORMS_HOUSTON_INPUT="$(manifest_value "$OUTPUT_KEYBOARD_CHANGE/houston/manifest.env" input_sha256)"
PRE_WAVEFORMS_LAUNCHPAD_INPUT="$(manifest_value "$OUTPUT_KEYBOARD_CHANGE/launchpad/manifest.env" input_sha256)"
PRE_WAVEFORMS_GROOVEBOX_INPUT="$(manifest_value "$OUTPUT_KEYBOARD_CHANGE/groovebox/manifest.env" input_sha256)"
printf '%s\n' 'waveforms source v2' > "$WAVEFORMS/src/index.ts"
OUTPUT_WAVEFORMS_CHANGE="$WORK_DIR/output-waveforms-change"
run_prepare host v22.12.0 "$OUTPUT_WAVEFORMS_CHANGE"
[ "$(grep -c '^ci:' "$NPM_LOG")" -eq 2 ]
[ "$(grep -c '^build:' "$NPM_LOG")" -eq 2 ]
grep -qxF 'ci:houston' "$NPM_LOG"
grep -qxF 'build:houston' "$NPM_LOG"
grep -qxF 'ci:groovebox' "$NPM_LOG"
grep -qxF 'build:groovebox' "$NPM_LOG"
[ "$(manifest_value "$OUTPUT_WAVEFORMS_CHANGE/houston/manifest.env" input_sha256)" != "$PRE_WAVEFORMS_HOUSTON_INPUT" ]
[ "$(manifest_value "$OUTPUT_WAVEFORMS_CHANGE/launchpad/manifest.env" input_sha256)" = "$PRE_WAVEFORMS_LAUNCHPAD_INPUT" ]
[ "$(manifest_value "$OUTPUT_WAVEFORMS_CHANGE/groovebox/manifest.env" input_sha256)" != "$PRE_WAVEFORMS_GROOVEBOX_INPUT" ]

OUTPUT_CHROOT="$WORK_DIR/output-chroot"
mkdir -p "$OUTPUT_CHROOT"
printf 'leave me alone\n' > "$OUTPUT_CHROOT/sentinel"
set +e
run_prepare chroot v22.12.0 "$OUTPUT_CHROOT"
chroot_status=$?
set -e
[ "$chroot_status" -eq 20 ]
[ "$(<"$OUTPUT_CHROOT/sentinel")" = 'leave me alone' ]

OUTPUT_HOST_ERROR="$WORK_DIR/output-host-error"
set +e
run_prepare host v22.11.0 "$OUTPUT_HOST_ERROR" "$WORK_DIR/empty-cache"
host_error_status=$?
set -e
[ "$host_error_status" -eq 1 ]
[ ! -e "$OUTPUT_HOST_ERROR" ]

OUTPUT_VITE_ERROR="$WORK_DIR/output-vite-error"
export VITE_ACCIDENTAL_SECRET=do-not-embed
set +e
run_prepare auto v22.12.0 "$OUTPUT_VITE_ERROR"
vite_error_status=$?
set -e
unset VITE_ACCIDENTAL_SECRET
[ "$vite_error_status" -eq 1 ]
[ ! -e "$OUTPUT_VITE_ERROR" ]

cat > "$STUB_DIR/id" <<'EOF_ID'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF_ID
chmod +x "$STUB_DIR/id"
OUTPUT_ROOT_FALLBACK="$WORK_DIR/output-root-fallback"
set +e
run_prepare auto v22.12.0 "$OUTPUT_ROOT_FALLBACK" "$WORK_DIR/root-empty-cache"
root_fallback_status=$?
set -e
[ "$root_fallback_status" -eq 20 ]
[ ! -e "$OUTPUT_ROOT_FALLBACK" ]

if run_prepare invalid v22.12.0 "$WORK_DIR/output-invalid-mode"; then
  printf 'invalid application build mode was accepted\n' >&2
  exit 1
fi

printf 'prepare_app_assets fixture test passed\n'
