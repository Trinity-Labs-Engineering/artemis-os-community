#!/bin/sh
# Close VSCodium/VS Code and finish extension installations before cleanup.
# Only rebuildable download caches are removed; installed extensions are kept.
set -eu
printf 'Disk usage before cleanup:\n'
df -h / /data
if command -v npm >/dev/null 2>&1; then
  npm cache clean --force
fi
sudo apt-get clean
for extension_cache in \
  "$HOME/.vscodium-server/data/CachedExtensionVSIXs" \
  "$HOME/.vscode-server/data/CachedExtensionVSIXs" \
  "$HOME/.vscodium-server/data/CachedExtensionVSIXs.backup" \
  "$HOME/.vscode-server/data/CachedExtensionVSIXs.backup" \
  "$HOME/.config/VSCodium/CachedExtensionVSIXs" \
  "$HOME/.config/Code/CachedExtensionVSIXs"; do
  if [ -d "$extension_cache" ]; then
    find "$extension_cache/." -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
  fi
done
printf 'Disk usage after cleanup:\n'
df -h / /data
