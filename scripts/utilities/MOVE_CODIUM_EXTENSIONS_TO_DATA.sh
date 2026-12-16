#!/bin/sh
# Close VSCodium and wait for extension installations before running.
# After installing a new image, use --reuse-existing to reconnect the stored
# extensions. Any new root-side directory is retained as a .backup directory.
set -eu
reuse_existing=false
case "${1-}" in
  '') ;;
  --reuse-existing) reuse_existing=true ;;
  *) echo "Usage: $0 [--reuse-existing]" >&2; exit 2 ;;
esac
base="$HOME/.vscodium-server"
dest="/data/artemis/vscodium-server"
mountpoint -q /data || { echo '/data is not mounted; stopping.' >&2; exit 1; }
mkdir -p "$dest"
move_store() {
  source=$1
  target=$2
  if [ -L "$source" ]; then
    [ "$(readlink "$source")" = "$target" ] && [ -d "$target" ] || { echo "Unexpected or broken symlink: $source" >&2; exit 1; }
    echo "Already relocated: $source"
    return
  fi
  [ ! -e "$source.backup" ] || { echo "Backup exists: $source.backup" >&2; exit 1; }
  mkdir -p "$(dirname "$source")" "$(dirname "$target")"
  if [ -e "$target" ]; then
    [ "$reuse_existing" = true ] && [ -d "$target" ] || { echo "Destination exists: $target. To reconnect it, rerun with --reuse-existing." >&2; exit 1; }
    if [ -e "$source" ]; then
      [ -d "$source" ] || { echo "Unexpected file: $source" >&2; exit 1; }
      mv "$source" "$source.backup"
      if ! ln -s "$target" "$source"; then
        mv "$source.backup" "$source"
        exit 1
      fi
      echo "Preserved previous directory at $source.backup"
    else
      ln -s "$target" "$source"
    fi
    echo "Reconnected $source to $target"
    return
  fi
  if [ -d "$source" ]; then
    cp -a "$source" "$target"
    diff -qr "$source" "$target" >/dev/null || { echo "Copy verification failed; original retained: $source" >&2; exit 1; }
    mv "$source" "$source.backup"
    if ln -s "$target" "$source"; then
      rm -rf -- "$source.backup"
    else
      mv "$source.backup" "$source"
      exit 1
    fi
  elif [ ! -e "$source" ]; then
    mkdir -p "$target"
    ln -s "$target" "$source"
  else
    echo "Unexpected file: $source" >&2; exit 1
  fi
  echo "Relocated $source to $target"
}
move_store "$base/extensions" "$dest/extensions"
move_store "$base/data/CachedExtensionVSIXs" "$dest/CachedExtensionVSIXs"
df -h / /data
