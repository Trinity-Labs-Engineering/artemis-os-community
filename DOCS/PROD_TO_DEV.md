# Prod to Dev

## Use the Launchpad Wizard First

Keep the original card and an off-device backup. Flash a **separate development card** with the writable standard image. Use signed standard updates to keep that card writable. An SD production update makes the system read-only and disables Prod to Dev. Never remount it, change a profile marker or delete the working installation.

1. Start from a fresh boot. Stay in Launchpad throughout setup. Switching between Houston and Launchpad before the environments and both UIs are ready can interrupt startup. Close VSCodium and connect to Wi-Fi.
2. Check space on **root**, independently of the transfer volume and card capacity. Opening needs 3 GiB free and the build reserves 512 MiB. Allow extra space for dependencies and the previous installation.
3. Choose **Prod To Dev** in recovery or tap a non-network Launchpad title ten times. Enter your Git identity and register the displayed **public** SSH key with GitHub. While the repositories are private the account needs read access to all of them.
4. Confirm replacement. The wizard clones `dev` from `Trinity-Labs-Engineering/artemis-os-community` into a hidden sibling. It uses the registered SSH key, isolates Git URL rewrites, verifies community destinations and initialises pinned runtime dependencies. It prepares the firmware and Launchpad environments and builds both UIs. It checks the live installation before exchanging the two directories atomically.
5. Wait for success, then reboot. Keep the reported `.artemis-stage-*` folder until launch, recovery, Git and local edits have been checked. If interrupted, preserve both folders and the log in `/data/artemis/settings/appman`. Check the failed command and available space before retrying. Use another development card if necessary.

A factory installation can already contain `~/artemis-os` without Git metadata. **Use the wizard for that installation.** A supported card needs a trusted source policy, standard profile, explicit development user and writable ext4 root and data partitions. Use a matching signed standard update to bring an older development card up to date.

## Manual Setup Over SSH

Use the configured development account. First inspect the installation.

~~~bash
df -h / /data
du -sh ~/artemis-os ~/.vscodium-server 2>/dev/null
ls -ld ~/artemis-os ~/artemis-os/.git 2>/dev/null
~~~

Use your registered key. If you have no key pair, run `ssh-keygen -t ed25519` and choose an unused filename. Never overwrite either half of a key pair. For the default key, display only `cat ~/.ssh/id_ed25519.pub` and register it in [GitHub SSH settings](https://github.com/settings/keys). Check GitHub's published host fingerprint before accepting a new host key. Keep private keys on the device.

### Fresh Clone Only When the Installation Path Is Absent

Use this route only on a prepared standard development card with no installation at the target. An installed tree, a symlink or an unrecognised policy is a reason to stop.

~~~bash
(
  set -eu
  cd "$HOME"
  test ! -e artemis-os && test ! -L artemis-os || exit 1
  /usr/local/sbin/artemis-source-policy --before-clone
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  git clone --depth=1 --filter=blob:none --branch dev \
    git@github.com:Trinity-Labs-Engineering/artemis-os-community.git artemis-os
  cd artemis-os
  ARTEMIS_GIT_TRANSPORT=ssh ./scripts/device_bootstrap.sh --community
)
~~~

### Existing Development Checkout

Use this only for an existing Git working tree. If any check fails, stop and inspect your edits, checkout and origin. A factory tree without `.git` belongs in the wizard.

~~~bash
(
  set -eu
  cd "$HOME/artemis-os"
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  /usr/local/sbin/artemis-source-policy --bootstrap
  test -d .git
  test "$(git rev-parse --is-inside-work-tree)" = true
  test "$(git rev-parse --show-toplevel)" = "$HOME/artemis-os"
  test "$(git remote get-url origin)" = git@github.com:Trinity-Labs-Engineering/artemis-os-community.git
  test -z "$(git status --porcelain --ignore-submodules=none)"
  git switch dev
  git pull --ff-only --no-recurse-submodules origin dev
  ARTEMIS_GIT_TRANSPORT=ssh ./scripts/device_bootstrap.sh --community
)
~~~

The device uses shallow, blob-filtered checkouts of pinned runtime sources. The firmware comes from `artemis-fw-runtime-community`, artwork uses the runtime pin, Files uses Trinity’s `nnn` fork and the MIDI library uses OpenMIDI. Reference photos and build-only dependencies are omitted. Use `--source-only` only to skip firmware environment setup. Reserve `scripts/bootstrap.sh` and `scripts/init.sh` for build hosts. Avoid a blanket recursive submodule update on the device.

### Complete a Manual Setup

Check the selected revisions. Create a branch in the specific module you intend to edit. Reopen the repository in your editor after setup if the tree looks stale.

~~~bash
cd ~/artemis-os
./main.sh source
cat DOCS/FINGERPRINT.tsv
git config --global user.name "YOUR_NAME"
git config --global user.email "YOUR_EMAIL"
~~~

For space, install needed VSCodium extensions first and close the editor. If necessary use `./scripts/utilities/MOVE_CODIUM_EXTENSIONS_TO_DATA.sh --reuse-existing` to relocate extensions and `./scripts/utilities/CLEAR_SPACE.sh` to remove rebuildable download caches. Inspect any `~/.vscodium-server/extensions.backup` directories separately. Preserve unique files and verify any backup moved to `/data` with `rsync -anc`. You can install `btop` with `sudo apt install btop` if useful.

Prepare the isolated motherboard reset tools and the recovery terminal's GTK, VTE and layer-shell dependencies. Repeat the firmware step after changing firmware branches and the Launchpad step after recovery runtime changes. Stop on any failure.

~~~bash
(
  set -eu
  cd ~/artemis-os
  ARTEMIS_SKIP_PIP_UPGRADE=1 ./main.sh -f init
  ARTEMIS_SKIP_PIP_UPGRADE=1 ./main.sh -l init
  ./main.sh -h build
  ./main.sh -l build
)
~~~

After all steps succeed, reboot with `sudo reboot`. Check both applications and the recovery terminal before resuming development. See the [developer guide](DEV.md) for individual builds and tests.
