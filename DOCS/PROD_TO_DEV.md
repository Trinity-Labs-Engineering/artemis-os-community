# Convert a production pedal to a development checkout
NOTE - While completing Prod to Dev, you should NOT move between houston and launchpad, as this will crash the device unless you have completed Step 7.

    IT IS ADVISED THAT YOU REMAIN IN LAUNCHPAD FROM A FRESH BOOT DURING THIS DEV SETUP

# Bringup Steps From Prod
1. SSH in
2. Make sure you have an SSH key on the device for Git

```bash
ssh-keygen -t ed25519 -C "YOUR_EMAIL_HERE"
cat ~/.ssh/id_ed25519.pub
```

- Copy this result and set up a new Git ssh key via https://github.com/

3. Check space before cloning. Reuse an existing development checkout; preserve
   local edits and do not delete the running application's source tree.

```bash
df -h / /data
du -sh ~/artemis-os ~/.vscodium-server 2>/dev/null
# Only for a NEW checkout; omit this command if ~/artemis-os already exists.
git clone --depth=1 --filter=blob:none --branch dev \
  git@github.com:Trinity-Labs-Engineering/artemis-os-community.git ~/artemis-os
```
- NOTE - You will need to type the word 'yes' when prompted during the above
       - Also, right click on artemis-os to close then re-open the repo for the source tree to update!

4. Switch to the development branch of artemis-os (dev), and:

```bash
cd ~/artemis-os
git switch dev
git pull --ff-only --no-recurse-submodules origin dev
./scripts/device_bootstrap.sh
```

The device bootstrap checks out pinned commits with shallow, blob-filtered
submodule clones, excludes build-only dependencies, and omits artwork reference
images while keeping the runtime artwork and Markdown instructions. It does not
build the system. Use `--source-only` to skip firmware Python environment setup.
This is the device entrypoint; `scripts/bootstrap.sh` and `scripts/init.sh` are
for the full build-host source tree. Do not use a blanket recursive submodule
update on the pedal. Existing full Git histories are not automatically removed.
Shallow modules are configured to discover all remote branches. Private Trinity
repositories use the device's existing GitHub SSH key.

If the root partition fills during bootstrap, close VSCodium and clear the
rebuildable caches from the checkout root. Check the free space and retry.

```bash
cd ~/artemis-os
./scripts/utilities/CLEAR_SPACE.sh
df -h / /data
./scripts/device_bootstrap.sh
```

5. Inspect the actual source revisions on the pedal. The bootstrap selects the
   parent repository's pins. Keep them for a matching build, or create a branch
   in the individual module you intend to edit.

```bash
./main.sh source
cat DOCS/FINGERPRINT.tsv
```

6. Clear rebuildable download caches. This keeps installed extensions, source,
   presets, recordings, firmware identities, and deployed binaries.

    NOTE - Install any dev extension used by vscode / codium you need before running this next step

```bash
cd ~/artemis-os
./scripts/utilities/MOVE_CODIUM_EXTENSIONS_TO_DATA.sh --reuse-existing # Moves codium extensions to the data partition
sudo apt install btop # Recommended dev tool
./scripts/utilities/CLEAR_SPACE.sh
```

If the root partition is full but `/data` has space, inspect old
`~/.vscodium-server/extensions.backup` directories separately. Keep installed or
unique extension contents; relocate a needed backup to `/data`, verify it with
`rsync -anc --delete`, and only then remove the verified original. The cleanup
script removes VSIX installer caches, including their `.backup` cache folders,
but does not remove extension installations or backups of those installations.

Configure the Git identity for commits you create on this device:
```bash
git config --global user.email "YOUR_EMAIL_HERE"
git config --global user.name "YOUR_USERNAME_HERE"
```

7. Build houston and launchpad

```bash
cd ~/artemis-os
# Re-run this after selecting the artemis-fw branch. It installs the isolated
# Python runtime used to reset the motherboard when Houston starts.
ARTEMIS_SKIP_PIP_UPGRADE=1 ./main.sh -f init
# Installs the native recovery terminal's GTK/VTE/layer-shell runtime as well
# as Launchpad's existing dependencies. Re-run after recovery runtime changes.
ARTEMIS_SKIP_PIP_UPGRADE=1 ./main.sh -l init
./main.sh -h build
./main.sh -l build
```

8. Reboot

```bash
sudo reboot
```

After reboot, use the [developer guide](DEV.md) for editing, individual app builds, tests and comparing the pedal with a workstation.
