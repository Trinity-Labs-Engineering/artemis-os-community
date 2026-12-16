# Developing Artemis OS

## Fork before you start

Designated Trinity maintainers may push directly to main and dev. Everyone else works on a topic branch in a fork of each community repository they want to change. Sending a pull request (PR) is optional. Choose the same Trinity branch for the base and PR target. Private reviewers without forking access can keep changes on a local branch.

| What you're working on | Base and PR target |
| --- | --- |
| New features and everyday fixes | `dev` |
| A fix for the stable line, or a repository with only a stable branch | `main` |
| Trinity's changes to third-party projects | `trinity-dev` or `trinity-main` |

Use `trinity-dev` for routine Guitarix work and `trinity-main` for stable fixes.
Surge XT and NeuralAmpModelerCore use `trinity-main` for Artemis changes.
AppMan pins the [Trinity nnn fork](https://github.com/Trinity-Labs-Engineering/nnn/tree/artemis)
on `artemis`. Start Files changes there and update AppMan's gitlink after review.
Check the **base repository** and **base branch** when opening a PR on
a fork of a third-party project.
Select the Trinity fork even if GitHub suggests the original project.

### Start an OS change

On [artemis-os](https://github.com/Trinity-Labs-Engineering/artemis-os-community),
select **Fork**. You can leave **Copy the default branch only** selected.
The fetch below gets the current branches directly from Trinity.

Replace `YOUR-USERNAME` with your GitHub account and `my-change` with a
short branch name. For a stable fix,
use `upstream/main` in the switch command.

```bash
git clone https://github.com/YOUR-USERNAME/artemis-os-community.git
cd artemis-os-community
git remote add upstream https://github.com/Trinity-Labs-Engineering/artemis-os-community.git
git fetch upstream
git switch --no-track -c my-change upstream/dev
./scripts/bootstrap.sh
```

Here, `origin` is your fork and `upstream` is Trinity. After committing and
testing your changes, run `git push -u origin HEAD`. To submit changes, open a PR from your topic
branch to the Trinity branch you started from. Describe what changed and
how you tested it.

### Change a submodule

Forking the OS leaves each submodule pointing to its own repository. First
initialize the pinned sources as described below. For an app change, fork
the app separately. For example, after forking Houston, run these commands
from the OS root with a clean Houston checkout.

```bash
git -C src/houston remote add fork https://github.com/YOUR-USERNAME/houston-community.git
git -C src/houston fetch origin dev
git -C src/houston switch --no-track -c my-ui-change FETCH_HEAD
```

After testing and committing inside Houston, run
`git -C src/houston push -u fork HEAD` and open a PR against
`Trinity-Labs-Engineering/houston-community` on `dev`. Keep personal fork URLs out
of `.gitmodules`. If the OS needs a new pin, wait for the submodule PR
to merge and use the accepted commit in a separate parent PR.

Run the remaining commands from the root of `artemis-os-community`. The parent
repository pins the applications and their dependencies. Start with those
revisions for a matching set of apps, artwork and shared UI components.

## Preview a React UI on a workstation

On a Linux desktop, install Git, Node.js 22.12 or newer with npm, Python 3 with venv support, Gamescope and Chromium. Use a Git identity with read access to the project repositories. This checkout initializes the sources needed to preview and build all three frontends.

```bash
./scripts/bootstrap.sh
```

Launchpad also runs a local Python backend. Install its requirements once and select that interpreter in the shell where you run the preview.

```bash
python3 -m venv ~/.venvs/artemis-ui
~/.venvs/artemis-ui/bin/python -m pip install -r src/launchpad/requirements.txt
export LAUNCHPAD_PYTHON_BIN="$HOME/.venvs/artemis-ui/bin/python"
```

Edit `src/<app>/ui/src/`, then run one preview at a time.

```bash
./main.sh ui --launchpad
./main.sh ui --houston
./main.sh ui --groovebox
```

Each command builds a temporary frontend and opens a 1560×720 kiosk. Press Ctrl-C and rerun it to see the next edit. Set `CHROMIUM_BIN` if your browser has a different executable name. Launchpad uses port 8764 and temporary session data. Houston and Groovebox serve static builds on a free loopback port. Use a pedal to exercise the audio engine, MIDI, footswitches and other hardware-backed actions.

## Build the assets used by the device

| Command | What gets built |
| --- | --- |
| `./main.sh -h build` | Houston's React frontend in `src/houston/ui/dist/`. The build checks for the OpenMIDI catalogue in `src/midi-library/data/`. |
| `./main.sh -l build` | Launchpad's frontend and its WebKiosk on-screen keyboard extension. The build validates staged assets before installing them. |
| `./main.sh -g build` | Groovebox's React frontend in `src/groovebox/ui/dist/`. |
| `./main.sh build` | All three builds in sequence. A failed build stops the sequence. |

These commands also work on a headless build host. They use each app's own npm lockfile and build script. Use `./main.sh plugin --help` for ARM64 native services. For a complete OS image, start from a clean build-host checkout, run `./scripts/bootstrap.sh` to prepare its pinned sources, and follow the [image build guide](../build/README.md).

## Work on a pedal

Keep the production card intact. Follow [Prod To Dev](PROD_TO_DEV.md) on separate writable standard media.

For ordinary development on a converted pedal:

1. SSH in as the device user and run `cd ~/artemis-os`. On a new device checkout, `./scripts/device_bootstrap.sh` initializes the pinned runtime submodules and firmware Python environment. Run it before starting local edits.
2. Check `git -C src/houston status -sb` (substitute the app you are editing). A pinned submodule often has a detached HEAD. For a contribution, follow [Change a submodule](#change-a-submodule) before editing. To reproduce an issue at the exact device pin, use `git -C src/houston switch -c reproduce-at-pin` instead.
3. Run the build for the app you changed. Reopen the app to load the new bundle. After rebuilding Launchpad, a reboot reloads the kiosk. From SSH, `journalctl -b -u artemis-kiosk.service` shows startup errors for this boot.
4. Use `./main.sh test -L houston` to list suites and prerequisites and `./main.sh test houston` to run that module. Substitute `launchpad` or `groovebox` for the other apps. Use `./main.sh --help` for the rest of the developer commands. The recovery menu’s **ACP-CLI** opens the firmware console using the device firmware environment.

Pin nested modules such as AppMan in their immediate parent first. For an intentional release pin change, regenerate the source lock on the full build host using `./scripts/update-source-lock.sh`.

## Compare two checkouts

Run `./main.sh source` in each checkout, then compare the two tab-separated files. For example, from a workstation with a configured SSH alias named `pedal`:

```bash
./main.sh source
ssh pedal 'cd ~/artemis-os && ./main.sh source'
scp pedal:artemis-os/DOCS/FINGERPRINT.tsv /tmp/artemis-pedal.tsv
diff -u DOCS/FINGERPRINT.tsv /tmp/artemis-pedal.tsv
```

Rows are grouped by source and sorted by checkout-relative path. The path distinguishes multiple copies of dependencies such as JUCE. Public upstream projects and Trinity-maintained forks of public projects such as Guitarix and Surge XT share a group. Grouping uses local project metadata and works offline.

An attached branch shows its actual name. `DETACHED` means the seven-character commit identifies the checked-out revision directly. `NOT_CHECKED_OUT` shows the pin recorded in the parent index. Descendants become visible once their parent is checked out. Use `git status` inside the relevant repo to compare uncommitted work separately. The generated report is ignored by Git and independent of image-build verification.


## Pin a Reviewed Change

When proposing changes from a fork, use a topic branch for each repository. Land the innermost child first, for example artwork on main before Houston. In each parent, check out the merged child commit, stage the gitlink and submit a separate PR. Wait for the accepted parent commit before updating the OS. Use a full clean host checkout and verify each proposed pin is available from the URL in its parent.

~~~bash
git -C src/houston fetch origin
git -C src/houston switch --detach MERGED_COMMIT
git add src/houston
./scripts/update-source-lock.sh
git add build/config/source-lock.env
./scripts/update-source-lock.sh --check
./build/scripts/verify_source_lock.sh
git diff --cached --submodule
~~~

Replace MERGED_COMMIT with the reviewed SHA. Refresh affected acknowledgements and licence inventories, commit on the OS topic branch and open the OS PR last. Bootstrap uses HTTPS by default. Only maintainers who need private SSH access should opt in for a single command with ARTEMIS_GIT_TRANSPORT=ssh ./scripts/bootstrap.sh.
