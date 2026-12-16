# Command runners

Invoke these scripts through the repository's `main.sh`. The developer commands accept `--help`.

| Implementation | Command | Behavior |
| --- | --- | --- |
| `auto.sh` | `./main.sh auto -b [OPTIONS]` | Build the locked image and bundle. Use `--sd-production` for the SD storage profile and `--use-prebuilt-plugins` to reuse staged ARM64 services. |
| `auto.sh` | `./main.sh auto -s` or `-c` | Download to the PC, then copy to the mounted USB update volume. [Transfer settings](../utilities/README.md) |
| `source.py` | `./main.sh source` | Write the grouped checkout inventory to `DOCS/FINGERPRINT.tsv`. Compare two reports using `diff -u`. [Developer guide](../../DOCS/DEV.md) |
| `plugin.sh` | `./main.sh plugin [NAME ...]` | Build and stage the selected ARM64 binaries, or all by default. Use `-i` to install dependencies and `-s USER@HOST` to sync the target sysroot. The help lists the supported names. |
| `test.sh` | `./main.sh test -a\|MODULE\|-L [MODULE]` | Run the registered suites or list host eligibility. `./main.sh test qc --help` lists the bench options. |
| `ui.sh` | `./main.sh ui --launchpad\|--houston\|--groovebox` | Build one React frontend with Vite and open it in a 1560×720 Gamescope/Chromium kiosk. Requires Node 20+, npm and Python 3. Launchpad also uses its Python backend and pyserial. Houston and Groovebox serve temporary static builds. Device audio and hardware functions require their backends. Ctrl-C ends the session. |
| `update.sh` | `./main.sh update [MODULE]` | Pull each attached branch from its configured upstream using fast-forward-only merges. Stash and restore local edits. JUCE stays pinned. A targeted Launchpad update rebuilds its UI. On detached HEAD the runner uses the configured module branch or origin's default. |
| `update-all.sh` | `./main.sh update --locked` | Pull the parent branch and restore its pinned sources, then verify the source lock. Requires an upstream on the parent branch. |
| `build-all.sh` | `./main.sh build` | Run the Houston, Groovebox and Launchpad component builds in sequence. |
