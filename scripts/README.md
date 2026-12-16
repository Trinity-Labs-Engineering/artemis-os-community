# Artemis scripts

Run `./main.sh --help` from the checkout for the developer command list. The image builder, device provisioning tools and source-lock checks use the paths below.

| Script | Purpose |
| --- | --- |
| `build.sh` | Build the locked OS image and RAUC bundle as a normal user. Run `./main.sh auto -b --help` for storage and plugin options. |
| `artemis-build-trixie` | Run the image build or a supplied command inside the host's installed Trixie build environment. Use `--help` for build flags and path requirements. |
| `bootstrap.sh` | Initialize the pinned build sources and verify the source lock. Run from the parent checkout with `./main.sh bootstrap`. |
| `init.sh` | Synchronize submodule URLs and invoke the build-host bootstrap. Run from the checkout. |
| `device_bootstrap.sh` | Initialize the smaller device source tree. Pass `--source-only` to skip the firmware Python environment. |
| `update-source-lock.sh` | Record clean, checked-out source revisions in the lock file. Use `--check` to compare them without writing. |

## Script directories

- [runners](runners/README.md) implements the commands exposed by `main.sh`.
- [utilities](utilities/README.md) contains bundle transfer, disk usage and cache tools.
- [device](device/README.md) contains installed-device diagnostics and hotfixes.
- [testing](testing/README.md) discovers and reports software tests.
- [preset_switching_test](preset_switching_test/README.md) contains the audio measurement and relay tests.
- [qc_testing](qc_testing/README.md) coordinates per-pedal qualification.
- `lib/build-profile.sh` sets profile-specific artifact names. `lib/device-assets.sh` configures the artwork sparse checkout and `lib/device-git.sh` configures runtime remotes and branch discovery. Bootstrap and build scripts source these files.
