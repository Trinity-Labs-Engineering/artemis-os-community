# Utilities

## Transfer a bundle

Run these commands on the workstation. Both use the artifact name for `ARTEMIS_BUILD_PROFILE` (default or sd-production). Set `ARTEMIS_BUNDLE_NAME` to override the filename.

1. `ARTEMIS_BUILD_HOSTNAME=build-server ARTEMIS_BUILD_REPO_DIR=/srv/artemis-os ./main.sh auto -s` runs `scp.sh` to fetch the bundle into `build/output/`. Supply an SSH config alias or hostname. `ARTEMIS_BUILD_USER` and `ARTEMIS_BUILD_IDENTITY_FILE` are optional. SSH can use the local agent or config.
2. Mount the device's USB transfer volume, then run `ARTEMIS_USB_MOUNT=/path/to/mount ./main.sh auto -c`. `copy.sh` writes to the volume's `Updates/` directory and flushes the filesystem. The caller needs write access to the mount. Unmount it before disconnecting. To have the helper handle mounting and unmounting, set `ARTEMIS_USB_DEVICE=/dev/disk/by-label/YOUR_VOLUME` instead. This mode uses sudo.

## Storage tools

| Script | Use |
| --- | --- |
| `CLEAR_SPACE.sh` | On the device with `/data` mounted, clean npm, apt and editor extension download caches. Close the editors first. Requires sudo for apt. |
| `MOVE_CODIUM_EXTENSIONS_TO_DATA.sh` | Relocate the user's VSCodium server extensions and download cache to the mounted data partition. Close VSCodium first. Use `--reuse-existing` after reimaging to reconnect existing data and preserve the local directories as backups. |
| `PROG_SIZE.sh [ROOT_DIR]` | Measure the installed Guitarix and SurgeXT footprint from a live root or mounted image. Defaults to `/`. |
| `SUB_SIZE.sh` | Run from a Git checkout to report worktree, Git database and combined disk usage for its configured submodules. |
