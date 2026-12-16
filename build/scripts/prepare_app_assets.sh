#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=build/scripts/lib.sh
. "$SCRIPT_DIR/lib.sh"

readonly ASSET_FORMAT="artemis-app-assets-v1"
readonly CHROOT_FALLBACK_EXIT=20

usage() {
  cat <<'USAGE'
Usage: prepare_app_assets.sh OUTPUT_DIR

Builds content-addressed Houston and Launchpad browser assets on the host without
modifying either nested source worktree. The output layout is:

  OUTPUT_DIR/houston/manifest.env
  OUTPUT_DIR/houston/dist/...
  OUTPUT_DIR/launchpad/manifest.env
  OUTPUT_DIR/launchpad/dist/...
  OUTPUT_DIR/launchpad/webkiosk/onscreen-keyboard.{js,css}
  OUTPUT_DIR/groovebox/manifest.env
  OUTPUT_DIR/groovebox/dist/...

Optional environment:
  ARTEMIS_REPO_ROOT=PATH          Source repository root, default: auto-detected
  ARTEMIS_BUILD_CACHE_DIR=PATH   Enables persistent caches below PATH:
                                  app-assets/ for completed artifacts
                                  npm/ for npm's content cache
  ARTEMIS_APP_BUILD_MODE=MODE    auto (default), host, or chroot
  ARTEMIS_ALLOW_ROOT_NPM=1       Explicitly allow npm lifecycle scripts as root

Host builds require Node.js ^20.19.0 or >=22.12.0. In chroot mode this command
does not create or replace OUTPUT_DIR and exits 20 so the image builder can run
its chroot fallback. Auto mode also exits 20 when an artifact is missing and the
host Node.js version is unavailable or unsupported. Host mode treats that case
as an error. Valid persistent cache hits do not require Node.js.

Exported VITE_* variables are rejected so host-specific configuration or secrets
cannot be embedded into an artifact without being represented by its input hash.
USAGE
}

sha256_file() {
  sha256sum "$1" | awk '{ print $1 }'
}

manifest_value() {
  local manifest="$1"
  local key="$2"

  awk -F= -v key="$key" '
    $1 == key {
      sub(/^[^=]*=/, "")
      print
      found = 1
      exit
    }
    END { if (!found) exit 1 }
  ' "$manifest"
}

emit_tree_records() {
  local root="$1"
  local label="$2"
  local path rel kind mode digest

  [ -d "$root" ] || die "asset input directory not found: $root"
  while IFS= read -r -d '' path; do
    rel="${path#"$root"/}"
    mode="$(stat -c '%a' "$path")"
    if [ -L "$path" ]; then
      kind=symlink
      digest="$(readlink "$path")"
    else
      kind=file
      digest="$(sha256_file "$path")"
    fi
    printf '%s\0%s\0%s\0%s\0%s\0' "$label" "$rel" "$kind" "$mode" "$digest"
  done < <(
    find "$root" -mindepth 1 \
      \( -type d \( \
        -name .git -o \
        -name node_modules -o \
        -name dist -o \
        -name .vite -o \
        -name __pycache__ \
      \) -prune \) -o \
      \( \( -type f -o -type l \) ! -name '*.pyc' -print0 \) |
      sort -z
  )
}

emit_complete_tree_records() {
  local root="$1"
  local label="$2"
  local path rel kind mode digest

  [ -d "$root" ] || return 1
  while IFS= read -r -d '' path; do
    rel="${path#"$root"/}"
    mode="$(stat -c '%a' "$path")"
    if [ -L "$path" ]; then
      kind=symlink
      digest="$(readlink "$path")"
    else
      kind=file
      digest="$(sha256_file "$path")"
    fi
    printf '%s\0%s\0%s\0%s\0%s\0' "$label" "$rel" "$kind" "$mode" "$digest"
  done < <(
    find "$root" -mindepth 1 \( -type f -o -type l \) -print0 | sort -z
  )
}

tree_digest() {
  local root="$1"
  local label="$2"

  {
    printf '%s\0' "$ASSET_FORMAT"
    emit_complete_tree_records "$root" "$label"
  } | sha256sum | awk '{ print $1 }'
}

source_digest() {
  local app="$1"
  local name

  case "$app" in
    houston)
      {
        printf '%s\0%s\0' "$ASSET_FORMAT" houston
        emit_tree_records "$HOUSTON_UI_DIR" ui
        for name in ReleaseNotesDialog.tsx releaseNotesDialog.css; do
          printf '%s\0%s\0' "$name" "$(sha256_file "$LAUNCHPAD_UI_DIR/src/$name")"
        done
        if [ -d "$RELEASE_NOTE_IMAGES_DIR" ]; then
          emit_tree_records "$RELEASE_NOTE_IMAGES_DIR" release-note-images
        fi
        emit_tree_records "$REPO_ROOT/src/i18n" i18n
        emit_tree_records "$ONSCREEN_KEYBOARD_DIR" on-screen-keyboard
        emit_tree_records "$WAVEFORMS_DIR" waveforms
        emit_tree_records "$HOUSTON_MODELS_DIR" models
        emit_tree_records "$HOUSTON_FW_STATES_DIR" fw_states
      } | sha256sum | awk '{ print $1 }'
      ;;
    launchpad)
      {
        printf '%s\0%s\0' "$ASSET_FORMAT" launchpad
        printf 'webkiosk-osk-v1\0'
        emit_tree_records "$LAUNCHPAD_UI_DIR" ui
        if [ -d "$RELEASE_NOTE_IMAGES_DIR" ]; then
          emit_tree_records "$RELEASE_NOTE_IMAGES_DIR" release-note-images
        fi
        emit_tree_records "$REPO_ROOT/src/i18n" i18n
        emit_tree_records "$ONSCREEN_KEYBOARD_DIR" on-screen-keyboard
      } | sha256sum | awk '{ print $1 }'
      ;;
    groovebox)
      {
        printf '%s\0%s\0' "$ASSET_FORMAT" groovebox
        emit_tree_records "$GROOVEBOX_UI_DIR" ui
        emit_tree_records "$WAVEFORMS_DIR" waveforms
      } | sha256sum | awk '{ print $1 }'
      ;;
    *)
      die "unknown app for source digest: $app"
      ;;
  esac
}

node_version_supported() {
  local version="${1#v}"
  local major minor patch suffix

  if [[ ! "$version" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)([+][0-9A-Za-z.-]+)?$ ]]; then
    return 1
  fi
  major="${BASH_REMATCH[1]}"
  minor="${BASH_REMATCH[2]}"
  patch="${BASH_REMATCH[3]}"
  suffix="${BASH_REMATCH[4]:-}"
  : "$patch" "$suffix"

  if [ "$major" -eq 20 ]; then
    [ "$minor" -ge 19 ]
  elif [ "$major" -eq 22 ]; then
    [ "$minor" -ge 12 ]
  else
    [ "$major" -gt 22 ]
  fi
}

cache_entry_valid() {
  local app="$1"
  local source_sha="$2"
  local entry="$3"
  local manifest="$entry/manifest.env"
  local expected_dist_sha actual_dist_sha node_version npm_version

  [ -f "$manifest" ] || return 1
  [ -f "$entry/dist/index.html" ] || return 1
  [ "$(manifest_value "$manifest" format 2>/dev/null || true)" = "$ASSET_FORMAT" ] || return 1
  [ "$(manifest_value "$manifest" app 2>/dev/null || true)" = "$app" ] || return 1
  [ "$(manifest_value "$manifest" input_sha256 2>/dev/null || true)" = "$source_sha" ] || return 1
  expected_dist_sha="$(manifest_value "$manifest" dist_sha256 2>/dev/null || true)"
  [ -n "$expected_dist_sha" ] || return 1
  node_version="$(manifest_value "$manifest" node_version 2>/dev/null || true)"
  npm_version="$(manifest_value "$manifest" npm_version 2>/dev/null || true)"
  node_version_supported "$node_version" || return 1
  [[ "$npm_version" =~ ^[0-9]+([.][0-9A-Za-z+-]+)*$ ]] || return 1
  actual_dist_sha="$(tree_digest "$entry/dist" dist)"
  [ "$actual_dist_sha" = "$expected_dist_sha" ] || return 1
  if [ "$app" = launchpad ]; then
    local suffix expected_osk_sha
    for suffix in js css; do
      [ -s "$entry/webkiosk/onscreen-keyboard.$suffix" ] || return 1
      expected_osk_sha="$(manifest_value "$manifest" "webkiosk_osk_${suffix}_sha256" 2>/dev/null || true)"
      [ "$(sha256_file "$entry/webkiosk/onscreen-keyboard.$suffix")" = "$expected_osk_sha" ] || return 1
    done
  fi
}

stage_onscreen_keyboard() {
  local stage_parent="$1"

  rsync -a --delete "$REPO_ROOT/src/i18n/" "$stage_parent/i18n/"
  mkdir -p "$stage_parent/onscreen-keyboard"
  rsync -a --delete --delete-excluded \
    --exclude '.git/' \
    --exclude 'node_modules/' \
    --exclude 'dist/' \
    --exclude '.vite/' \
    "$ONSCREEN_KEYBOARD_DIR/" "$stage_parent/onscreen-keyboard/"
}

stage_waveforms() {
  local stage_parent="$1"

  mkdir -p "$stage_parent/waveforms"
  rsync -a --delete --delete-excluded \
    --exclude '.git/' \
    --exclude 'node_modules/' \
    --exclude 'dist/' \
    --exclude '.vite/' \
    "$WAVEFORMS_DIR/" "$stage_parent/waveforms/"
}

link_onscreen_keyboard_dependencies() {
  local stage_root="$1"
  local staged_keyboard_dir

  staged_keyboard_dir="$(dirname "$stage_root")/onscreen-keyboard"
  # TypeScript resolves imports in the shared package from its own directory.
  # Give that directory the consuming UI's dependencies, including React and
  # its type declarations, without installing dependencies into the source.
  ln -sfn "$stage_root/ui/node_modules" "$staged_keyboard_dir/node_modules"
}

link_waveforms_dependencies() {
  local stage_root="$1"
  local staged_waveforms_dir

  staged_waveforms_dir="$(dirname "$stage_root")/waveforms"
  # Waveforms imports React from its own source directory. Point it at the
  # currently-building consumer so it resolves that UI's runtime and type
  # dependencies rather than retaining a previous app's dependency tree.
  ln -sfn "$stage_root/ui/node_modules" "$staged_waveforms_dir/node_modules"
}

stage_app() {
  local app="$1"
  local stage_root="$2"
  local shared_dialog_dir

  if [[ ( "$app" = houston || "$app" = launchpad ) && -d "$RELEASE_NOTE_IMAGES_DIR" ]]; then
    # Match the checkout layout expected by both applications' image imports.
    mkdir -p "$RUN_DIR/release-note-images"
    rsync -a --delete "$RELEASE_NOTE_IMAGES_DIR/" "$RUN_DIR/release-note-images/"
  fi

  case "$app" in
    houston)
      stage_onscreen_keyboard "$(dirname "$stage_root")"
      stage_waveforms "$(dirname "$stage_root")"
      shared_dialog_dir="$(dirname "$stage_root")/launchpad/ui/src"
      mkdir -p "$shared_dialog_dir"
      install -m 0644 "$LAUNCHPAD_UI_DIR/src/ReleaseNotesDialog.tsx" "$LAUNCHPAD_UI_DIR/src/releaseNotesDialog.css" "$shared_dialog_dir/"
      mkdir -p \
        "$stage_root/ui" \
        "$stage_root/models/objects/base/lib/pytarix/models" \
        "$stage_root/models/objects/base/lib/fw_states"
      rsync -a --delete --delete-excluded \
        --exclude '.git/' \
        --exclude 'node_modules/' \
        --exclude 'dist/' \
        --exclude '.vite/' \
        "$HOUSTON_UI_DIR/" "$stage_root/ui/"
      rsync -a --delete --delete-excluded \
        --exclude '__pycache__/' \
        --exclude '*.pyc' \
        "$HOUSTON_MODELS_DIR/" "$stage_root/models/objects/base/lib/pytarix/models/"
      rsync -a --delete \
        "$HOUSTON_FW_STATES_DIR/" "$stage_root/models/objects/base/lib/fw_states/"
      ;;
    launchpad)
      stage_onscreen_keyboard "$(dirname "$stage_root")"
      mkdir -p "$stage_root/ui"
      rsync -a --delete --delete-excluded \
        --exclude '.git/' \
        --exclude 'node_modules/' \
        --exclude 'dist/' \
        --exclude '.vite/' \
        "$LAUNCHPAD_UI_DIR/" "$stage_root/ui/"
      ;;
    groovebox)
      stage_waveforms "$(dirname "$stage_root")"
      mkdir -p "$stage_root/ui"
      rsync -a --delete --delete-excluded \
        --exclude '.git/' \
        --exclude 'node_modules/' \
        --exclude 'dist/' \
        --exclude '.vite/' \
        "$GROOVEBOX_UI_DIR/" "$stage_root/ui/"
      ;;
    *)
      die "unknown app to stage: $app"
      ;;
  esac
}

write_artifact_manifest() {
  local manifest="$1"
  local app="$2"
  local source_sha="$3"
  local dist_sha="$4"
  local node_version="$5"
  local npm_version="$6"

  {
    printf 'format=%s\n' "$ASSET_FORMAT"
    printf 'app=%s\n' "$app"
    printf 'input_sha256=%s\n' "$source_sha"
    printf 'dist_sha256=%s\n' "$dist_sha"
    printf 'node_version=%s\n' "$node_version"
    printf 'npm_version=%s\n' "$npm_version"
  } > "$manifest"
}

build_app_artifact() {
  local app="$1"
  local source_sha="$2"
  local artifact_dir="$3"
  local stage_root="$RUN_DIR/stage/$app"
  local dist_sha suffix

  log "building $app UI assets on the host"
  rm -rf "$stage_root" "$artifact_dir"
  mkdir -p "$stage_root" "$artifact_dir"
  stage_app "$app" "$stage_root"

  NPM_CONFIG_CACHE="$NPM_CACHE_DIR" \
  npm_config_cache="$NPM_CACHE_DIR" \
  NPM_CONFIG_UPDATE_NOTIFIER=false \
  npm_config_update_notifier=false \
  NPM_CONFIG_AUDIT=false \
  NPM_CONFIG_FUND=false \
    npm --prefix "$stage_root/ui" ci --prefer-offline --no-audit --no-fund
  case "$app" in
    houston)
      link_onscreen_keyboard_dependencies "$stage_root"
      link_waveforms_dependencies "$stage_root"
      ;;
    launchpad)
      link_onscreen_keyboard_dependencies "$stage_root"
      ;;
    groovebox)
      link_waveforms_dependencies "$stage_root"
      ;;
  esac
  NPM_CONFIG_CACHE="$NPM_CACHE_DIR" \
  npm_config_cache="$NPM_CACHE_DIR" \
  NPM_CONFIG_UPDATE_NOTIFIER=false \
  npm_config_update_notifier=false \
  NPM_CONFIG_AUDIT=false \
  NPM_CONFIG_FUND=false \
    npm --prefix "$stage_root/ui" run build

  if [ "$app" = launchpad ]; then
    NPM_CONFIG_CACHE="$NPM_CACHE_DIR" \
    npm_config_cache="$NPM_CACHE_DIR" \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    npm_config_update_notifier=false \
    NPM_CONFIG_AUDIT=false \
    NPM_CONFIG_FUND=false \
      npm --prefix "$stage_root/ui" run build:webkiosk-osk
    mkdir -p "$artifact_dir/webkiosk"
    for suffix in js css; do
      [ -s "$stage_root/webkiosk/dismiss_extension/onscreen-keyboard.$suffix" ] ||
        die "Launchpad keyboard build did not produce onscreen-keyboard.$suffix"
      install -m 0644 "$stage_root/webkiosk/dismiss_extension/onscreen-keyboard.$suffix" \
        "$artifact_dir/webkiosk/onscreen-keyboard.$suffix"
    done
  fi

  [ -f "$stage_root/ui/dist/index.html" ] || die "$app UI build did not produce dist/index.html"
  mkdir -p "$artifact_dir/dist"
  rsync -a --delete "$stage_root/ui/dist/" "$artifact_dir/dist/"
  dist_sha="$(tree_digest "$artifact_dir/dist" dist)"
  write_artifact_manifest \
    "$artifact_dir/manifest.env" "$app" "$source_sha" "$dist_sha" "$HOST_NODE_VERSION" "$HOST_NPM_VERSION"
  if [ "$app" = launchpad ]; then
    for suffix in js css; do
      printf 'webkiosk_osk_%s_sha256=%s\n' "$suffix" \
        "$(sha256_file "$artifact_dir/webkiosk/onscreen-keyboard.$suffix")" >> "$artifact_dir/manifest.env"
    done
  fi
  cache_entry_valid "$app" "$source_sha" "$artifact_dir" ||
    die "$app UI artifact failed validation after build"
}

publish_cache_entry() {
  local app="$1"
  local source_sha="$2"
  local artifact_dir="$3"
  local cache_entry="$4"
  local cache_parent publish_tmp

  cache_parent="$(dirname "$cache_entry")"
  mkdir -p "$cache_parent"
  publish_tmp="$(mktemp -d "$cache_parent/.${source_sha}.tmp.XXXXXX")"
  rsync -a --delete "$artifact_dir/" "$publish_tmp/"

  if mv -T "$publish_tmp" "$cache_entry" 2>/dev/null; then
    :
  else
    rm -rf "$publish_tmp"
  fi

  cache_entry_valid "$app" "$source_sha" "$cache_entry" ||
    die "$app UI cache entry failed validation after publish: $cache_entry"
}

prepare_artifact() {
  local app="$1"
  local source_sha="$2"
  local result_var="$3"
  local cache_entry=""
  local artifact_dir="$RUN_DIR/artifacts/$app"

  if [ "$CACHE_ENABLED" = "1" ]; then
    cache_entry="$APP_CACHE_ROOT/$app/$source_sha"
    if cache_entry_valid "$app" "$source_sha" "$cache_entry"; then
      log "reusing cached $app UI assets"
      printf -v "$result_var" '%s' "$cache_entry"
      return 0
    fi
    if [ -e "$cache_entry" ]; then
      warn "discarding invalid $app UI cache entry: $cache_entry"
      rm -rf "$cache_entry"
    fi
  fi

  build_app_artifact "$app" "$source_sha" "$artifact_dir"
  if [ "$CACHE_ENABLED" = "1" ]; then
    publish_cache_entry "$app" "$source_sha" "$artifact_dir" "$cache_entry"
    printf -v "$result_var" '%s' "$cache_entry"
  else
    printf -v "$result_var" '%s' "$artifact_dir"
  fi
}

publish_output() {
  local output_tmp published_backup=""
  local houston_dist_sha launchpad_dist_sha groovebox_dist_sha

  output_tmp="$(mktemp -d "$OUTPUT_PARENT/.${OUTPUT_BASE}.tmp.XXXXXX")"
  OUTPUT_TMP="$output_tmp"
  mkdir -p "$output_tmp/houston/dist" "$output_tmp/launchpad/dist" "$output_tmp/groovebox/dist"
  rsync -a --delete "$HOUSTON_ARTIFACT/dist/" "$output_tmp/houston/dist/"
  rsync -a --delete "$LAUNCHPAD_ARTIFACT/dist/" "$output_tmp/launchpad/dist/"
  mkdir -p "$output_tmp/launchpad/webkiosk"
  rsync -a --delete "$LAUNCHPAD_ARTIFACT/webkiosk/" "$output_tmp/launchpad/webkiosk/"
  rsync -a --delete "$GROOVEBOX_ARTIFACT/dist/" "$output_tmp/groovebox/dist/"
  install -m 0644 "$HOUSTON_ARTIFACT/manifest.env" "$output_tmp/houston/manifest.env"
  install -m 0644 "$LAUNCHPAD_ARTIFACT/manifest.env" "$output_tmp/launchpad/manifest.env"
  install -m 0644 "$GROOVEBOX_ARTIFACT/manifest.env" "$output_tmp/groovebox/manifest.env"

  houston_dist_sha="$(manifest_value "$HOUSTON_ARTIFACT/manifest.env" dist_sha256)"
  launchpad_dist_sha="$(manifest_value "$LAUNCHPAD_ARTIFACT/manifest.env" dist_sha256)"
  groovebox_dist_sha="$(manifest_value "$GROOVEBOX_ARTIFACT/manifest.env" dist_sha256)"

  [ "$(tree_digest "$output_tmp/houston/dist" dist)" = "$houston_dist_sha" ] ||
    die "Houston output asset validation failed"
  [ "$(tree_digest "$output_tmp/launchpad/dist" dist)" = "$launchpad_dist_sha" ] ||
    die "Launchpad output asset validation failed"
  [ "$(tree_digest "$output_tmp/groovebox/dist" dist)" = "$groovebox_dist_sha" ] ||
    die "Groovebox output asset validation failed"
  cache_entry_valid houston "$HOUSTON_SOURCE_SHA" "$output_tmp/houston" ||
    die "Houston output manifest validation failed"
  cache_entry_valid launchpad "$LAUNCHPAD_SOURCE_SHA" "$output_tmp/launchpad" ||
    die "Launchpad output manifest validation failed"
  cache_entry_valid groovebox "$GROOVEBOX_SOURCE_SHA" "$output_tmp/groovebox" ||
    die "Groovebox output manifest validation failed"

  if [ -e "$OUTPUT_DIR" ]; then
    [ -d "$OUTPUT_DIR" ] && [ ! -L "$OUTPUT_DIR" ] ||
      die "output path exists and is not a directory: $OUTPUT_DIR"
    published_backup="$(mktemp -d "$OUTPUT_PARENT/.${OUTPUT_BASE}.old.XXXXXX")"
    rmdir "$published_backup"
    mv -T "$OUTPUT_DIR" "$published_backup"
    OUTPUT_BACKUP="$published_backup"
  fi

  if mv -T "$output_tmp" "$OUTPUT_DIR"; then
    OUTPUT_TMP=""
    OUTPUT_BACKUP=""
    [ -z "$published_backup" ] || rm -rf "$published_backup"
  else
    [ -z "$published_backup" ] || mv -T "$published_backup" "$OUTPUT_DIR"
    OUTPUT_BACKUP=""
    die "could not publish application assets to $OUTPUT_DIR"
  fi
}

[ "${1:-}" != "--help" ] || { usage; exit 0; }
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

for required_command in awk find install ln mktemp mv npm readlink rsync sha256sum sort stat; do
  if [ "$required_command" = npm ]; then
    continue
  fi
  require_cmd "$required_command"
done

APP_BUILD_MODE="${ARTEMIS_APP_BUILD_MODE:-auto}"
case "$APP_BUILD_MODE" in
  auto|host|chroot) ;;
  *) die "ARTEMIS_APP_BUILD_MODE must be auto, host, or chroot" ;;
esac
ALLOW_ROOT_NPM="${ARTEMIS_ALLOW_ROOT_NPM:-0}"
case "$ALLOW_ROOT_NPM" in
  0|1) ;;
  *) die "ARTEMIS_ALLOW_ROOT_NPM must be 0 or 1" ;;
esac

if [ "$APP_BUILD_MODE" = chroot ]; then
  warn "application asset preparation deferred to the chroot (exit $CHROOT_FALLBACK_EXIT); output was not changed"
  exit "$CHROOT_FALLBACK_EXIT"
fi

while IFS= read -r environment_name; do
  case "$environment_name" in
    VITE_*)
      die "exported $environment_name is not allowed during deterministic application asset preparation; unset it before building"
      ;;
  esac
done < <(compgen -e | LC_ALL=C sort)

REPO_ROOT="${ARTEMIS_REPO_ROOT:-$(repo_root_from_script)}"
REPO_ROOT="$(cd "$REPO_ROOT" && pwd -P)"
HOUSTON_UI_DIR="$REPO_ROOT/src/houston/ui"
HOUSTON_MODELS_DIR="$REPO_ROOT/src/houston/models/objects/base/lib/pytarix/models"
HOUSTON_FW_STATES_DIR="$REPO_ROOT/src/houston/models/objects/base/lib/fw_states"
LAUNCHPAD_UI_DIR="$REPO_ROOT/src/launchpad/ui"
RELEASE_NOTE_IMAGES_DIR="$REPO_ROOT/release-note-images"
GROOVEBOX_UI_DIR="$REPO_ROOT/src/groovebox/ui"
ONSCREEN_KEYBOARD_DIR="$REPO_ROOT/src/onscreen-keyboard"
WAVEFORMS_DIR="$REPO_ROOT/src/waveforms"

for required_file in \
  "$HOUSTON_UI_DIR/package.json" \
  "$HOUSTON_UI_DIR/package-lock.json" \
  "$LAUNCHPAD_UI_DIR/package.json" \
  "$LAUNCHPAD_UI_DIR/package-lock.json" \
  "$LAUNCHPAD_UI_DIR/src/ReleaseNotesDialog.tsx" \
  "$LAUNCHPAD_UI_DIR/src/releaseNotesDialog.css" \
  "$GROOVEBOX_UI_DIR/package.json" \
  "$GROOVEBOX_UI_DIR/package-lock.json" \
  "$ONSCREEN_KEYBOARD_DIR/package.json" \
  "$WAVEFORMS_DIR/package.json"; do
  [ -f "$required_file" ] || die "application asset input not found: $required_file"
done
[ -d "$HOUSTON_MODELS_DIR" ] || die "Houston model inputs not found: $HOUSTON_MODELS_DIR"
[ -d "$HOUSTON_FW_STATES_DIR" ] || die "Houston firmware-state inputs not found: $HOUSTON_FW_STATES_DIR"

OUTPUT_REQUESTED="$1"
OUTPUT_PARENT_REQUESTED="$(dirname "$OUTPUT_REQUESTED")"
OUTPUT_BASE="$(basename "$OUTPUT_REQUESTED")"
case "$OUTPUT_BASE" in
  ''|.|..|/) die "invalid output directory: $OUTPUT_REQUESTED" ;;
esac
mkdir -p "$OUTPUT_PARENT_REQUESTED"
OUTPUT_PARENT="$(cd "$OUTPUT_PARENT_REQUESTED" && pwd -P)"
OUTPUT_DIR="$OUTPUT_PARENT/$OUTPUT_BASE"
[ "$OUTPUT_DIR" != "$REPO_ROOT" ] || die "output directory must not replace the source repository"
case "$OUTPUT_DIR/" in
  "$REPO_ROOT/src/houston/"*|"$REPO_ROOT/src/launchpad/"*|"$REPO_ROOT/src/groovebox/"*)
    die "output directory must not be inside a nested application worktree: $OUTPUT_DIR"
    ;;
esac
if [ -L "$OUTPUT_DIR" ]; then
  die "output directory must not be a symbolic link: $OUTPUT_DIR"
fi

RUN_DIR="$(mktemp -d "${TMPDIR:-/tmp}/artemis-app-assets.XXXXXX")"
OUTPUT_TMP=""
OUTPUT_BACKUP=""
cleanup() {
  if [ -n "${OUTPUT_BACKUP:-}" ] && [ ! -e "$OUTPUT_DIR" ] && [ -e "$OUTPUT_BACKUP" ]; then
    mv -T "$OUTPUT_BACKUP" "$OUTPUT_DIR" 2>/dev/null || true
  fi
  [ -z "${OUTPUT_TMP:-}" ] || rm -rf "$OUTPUT_TMP"
  rm -rf "$RUN_DIR"
}
trap cleanup EXIT

if [ -n "${ARTEMIS_BUILD_CACHE_DIR:-}" ]; then
  mkdir -p "$ARTEMIS_BUILD_CACHE_DIR"
  BUILD_CACHE_DIR="$(cd "$ARTEMIS_BUILD_CACHE_DIR" && pwd -P)"
  APP_CACHE_ROOT="$BUILD_CACHE_DIR/app-assets"
  NPM_CACHE_DIR="$BUILD_CACHE_DIR/npm"
  CACHE_ENABLED=1
  mkdir -p "$APP_CACHE_ROOT" "$NPM_CACHE_DIR"
  case "$OUTPUT_DIR/" in
    "$APP_CACHE_ROOT/"*)
      die "output directory must not replace or be nested inside the application artifact cache: $OUTPUT_DIR"
      ;;
  esac
else
  APP_CACHE_ROOT=""
  NPM_CACHE_DIR="$RUN_DIR/npm-cache"
  CACHE_ENABLED=0
  mkdir -p "$NPM_CACHE_DIR"
fi

HOUSTON_SOURCE_SHA="$(source_digest houston)"
LAUNCHPAD_SOURCE_SHA="$(source_digest launchpad)"
GROOVEBOX_SOURCE_SHA="$(source_digest groovebox)"
HOUSTON_ARTIFACT=""
LAUNCHPAD_ARTIFACT=""
GROOVEBOX_ARTIFACT=""

if [ "$CACHE_ENABLED" = "1" ] &&
   cache_entry_valid houston "$HOUSTON_SOURCE_SHA" "$APP_CACHE_ROOT/houston/$HOUSTON_SOURCE_SHA"; then
  HOUSTON_ARTIFACT="$APP_CACHE_ROOT/houston/$HOUSTON_SOURCE_SHA"
fi
if [ "$CACHE_ENABLED" = "1" ] &&
   cache_entry_valid groovebox "$GROOVEBOX_SOURCE_SHA" "$APP_CACHE_ROOT/groovebox/$GROOVEBOX_SOURCE_SHA"; then
  GROOVEBOX_ARTIFACT="$APP_CACHE_ROOT/groovebox/$GROOVEBOX_SOURCE_SHA"
fi
if [ "$CACHE_ENABLED" = "1" ] &&
   cache_entry_valid launchpad "$LAUNCHPAD_SOURCE_SHA" "$APP_CACHE_ROOT/launchpad/$LAUNCHPAD_SOURCE_SHA"; then
  LAUNCHPAD_ARTIFACT="$APP_CACHE_ROOT/launchpad/$LAUNCHPAD_SOURCE_SHA"
fi

HOST_NODE_VERSION=""
HOST_NPM_VERSION=""
if [ -z "$HOUSTON_ARTIFACT" ] || [ -z "$LAUNCHPAD_ARTIFACT" ] || [ -z "$GROOVEBOX_ARTIFACT" ]; then
  if [ "$(id -u)" -eq 0 ] && [ "$ALLOW_ROOT_NPM" != "1" ]; then
    if [ "$APP_BUILD_MODE" = auto ]; then
      warn "host npm lifecycle scripts are not run as root; application assets deferred to the chroot (exit $CHROOT_FALLBACK_EXIT)"
      exit "$CHROOT_FALLBACK_EXIT"
    fi
    die "host npm lifecycle scripts cannot run as root; set ARTEMIS_HOST_ASSET_USER for the image build"
  fi
  HOST_NODE_VERSION="$(node --version 2>/dev/null || true)"
  if [ -z "$HOST_NODE_VERSION" ] || ! node_version_supported "$HOST_NODE_VERSION"; then
    if [ "$APP_BUILD_MODE" = auto ]; then
      warn "host Node.js '$HOST_NODE_VERSION' does not satisfy ^20.19.0 or >=22.12.0; application assets deferred to the chroot (exit $CHROOT_FALLBACK_EXIT)"
      exit "$CHROOT_FALLBACK_EXIT"
    fi
    die "host Node.js ^20.19.0 or >=22.12.0 is required; found '${HOST_NODE_VERSION:-none}'"
  fi
  HOST_NODE_VERSION="${HOST_NODE_VERSION#v}"
  require_cmd npm
  HOST_NPM_VERSION="$(npm --version 2>/dev/null || true)"
  [[ "$HOST_NPM_VERSION" =~ ^[0-9]+([.][0-9A-Za-z+-]+)*$ ]] ||
    die "could not determine a valid host npm version"
fi

if [ -z "$HOUSTON_ARTIFACT" ]; then
  prepare_artifact houston "$HOUSTON_SOURCE_SHA" HOUSTON_ARTIFACT
else
  log "reusing cached Houston UI assets"
fi
if [ -z "$LAUNCHPAD_ARTIFACT" ]; then
  prepare_artifact launchpad "$LAUNCHPAD_SOURCE_SHA" LAUNCHPAD_ARTIFACT
else
  log "reusing cached Launchpad UI assets"
fi
if [ -z "$GROOVEBOX_ARTIFACT" ]; then
  prepare_artifact groovebox "$GROOVEBOX_SOURCE_SHA" GROOVEBOX_ARTIFACT
else
  log "reusing cached Groovebox UI assets"
fi

publish_output
log "prepared application assets at $OUTPUT_DIR"
