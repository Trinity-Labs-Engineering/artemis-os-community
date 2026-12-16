# Artemis OS

[Contributing](CONTRIBUTING.md) · [Software licence and exceptions](COPYING/COMMUNITY.md)

See [USB data transfer](build/USB_DATA_TRANSFER.md) for the CM5 OTG mass-storage
workflow, safety model, build options, and recovery procedure.

See the [licence grant](COPYING/README.md) and [third-party acknowledgements](COPYING/acknowledgements.md) for the terms covering individual components and device binaries.

## Getting Started

Clone the parent first. Run the bootstrap script from its root so the pinned Guitarix metadata uses HTTPS.

~~~bash
git clone https://github.com/Trinity-Labs-Engineering/artemis-os-community.git
cd artemis-os-community
./scripts/bootstrap.sh
./scripts/update-source-lock.sh --check
./build/scripts/verify_source_lock.sh
git submodule status --recursive
git status --porcelain
~~~

Expect a space before each submodule hash and an empty final status. A plain recursive clone can ask for SSH at a nested dependency.

## Documentation

- [Working in a fork and proposing changes](DOCS/DEV.md#fork-before-you-start)
- [Start an OS change](DOCS/DEV.md#start-an-os-change)
- [Developer runners](scripts/README.md)
- [Build an image and sign your own updates](build/README.md#owner-builds-and-private-development)
- [Use separate writable media for development](DOCS/PROD_TO_DEV.md)

## Run tests

The top-level runner discovers this checkout's registered module suites,
detects whether it is running on a build host or an installed Artemis device,
and writes strict timestamped Markdown certificates to `CERTS/`.

```bash
./main.sh test -a                 # all registered suites
./main.sh test houston            # one module
./main.sh test -L                 # list all suites and host eligibility
./main.sh test -L groovebox       # list one module's suites
./main.sh test qc                # one pedal: switching qualification, then relay QC
```

Run hardware suites only with the appropriate fixture. New tests inside registered suites are discovered automatically. Register new entrypoints in the runner.
A certificate passes only when every applicable, runnable suite passes. A
missing dependency is a blocking failure; a hardware or device-only suite is
skipped only when the detected environment cannot reasonably run it. Use
`ARTEMIS_TEST_ENV=build|device` and `ARTEMIS_EXTERNAL_MIXER=1|0` when automatic
detection needs an explicit correction. Set `ARTEMIS_HELIX_LT=1` only on the
external-mixer bench when the Helix LT baseline rig is connected.

The `artemis-os` suite includes a real signed RAUC verity smoke build through
`./main.sh auto -b`. It uses `ARTEMIS_BUILD_MODE=verity-smoke` to validate the bundle
toolchain without assembling a full disk image.


## Flash a Factory Image

Follow the [image guide](build/README.md#flash-image). A RAUC bundle updates an installed matching profile. It cannot initialise a card.
