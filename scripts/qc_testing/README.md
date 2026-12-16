# Manual QC runners

For rolling production QC across multiple units, use repository-root `./QC.sh`.
Choose a session or start a new one. The runner tracks each PCB through a USB
update, the 647-state relay/MIDI sweep, a matching-duration CM5 heat soak,
manual checks and verified factory reset. Run `add`, `connect` and `verify`
on the next PCB while the XR18 is busy. Once the rig is free and wired,
use `relay PCB` to start measurements. Verification stages the restricted
Manual song archive (supplied separately by the bench operator) for Houston to open
after the soak. Use `manual PCB pass` after all four checks and at least ten
power cycles with the configured off-time. Factory reset is a separate step.
The restricted bench fixture and commissioning instructions require separate access.
`./QC.sh --plan` and `./QC.sh --check` are offline and do not access the bench.

For an older **Prior** unit already waiting for manual checks, run
`./QC.sh --prepare-manual PCB [IP]` in a second terminal. This verifies the
original evidence, updates over SSH if needed and loads the Manual song.
Keep the original runner open for sign-off and factory reset.

This directory provides one stable, repository-level entry point for each
manual hardware QC test. The underlying test implementations remain in their
original locations; these runners resolve those locations independently of the
caller's current working directory and forward all arguments unchanged.

## XRUN performance soak

```bash
./scripts/qc_testing/run_xruns.sh
```

Runs Houston's release-gate performance audit. It uses the live Houston backend
and defaults to a 30-minute soak. Extra options are passed to
`src/houston/bin/performance_audit.py`, for example:

```bash
./scripts/qc_testing/run_xruns.sh --duration 300 --scenario five-minute-qc
```

The NAM summary is plugin-slot aware: standalone `NAM` pedals are reported as
Lite, while the `mnam.a`/`mnam.b` slots configured from the NAM page are
reported independently as Full/Standard. Legacy Guitarix packages expose only
the standalone runtime identity; their MNAM rows are explicitly labelled as
configured selection evidence until the package is upgraded.

## Preset switching: current song

```bash
./scripts/qc_testing/run_preset_switching_song.sh
```

Runs the end-to-end transition test for every ordered pair of active presets in
Houston's current Jam song. The existing `MIDI_PORT`, `AUDIO_DEVICE`, and
`ARTEMIS_HOST` environment overrides continue to work, and extra command-line
options are forwarded to the harness.

## Preset switching: worst-case songs

```bash
./scripts/qc_testing/run_preset_switching_worst_case.sh --repeats 5
```

Loads the generated `WORST_CASE` setlist over MIDI and measures all 20 ordered
preset pairs plus the next-song transition on every traversal. Five traversals
cover the song boundary from each of the first song's five sound presets.
Next Song uses the PC-driven Jam menu, preserving all five sound slots.

Calibration waits independently for one second before recording each reference.
Each transition has a 1.5-second capture window; the timing target stays 150 ms.
Every transition WAV is saved for review. Use the harness virtualenv as for the
current-song runner. See the [harness README](../preset_switching_test/README.md)
for fixture setup, navigation requirements, and release qualification limits.

## Preset switching: total real-pedal relay coverage

```bash
./scripts/qc_testing/run_preset_switching_relay_coverage.sh
```

Runs all 647 physical relay states. The existing `MIDI_PORT`, `MIDI_CHANNEL`,
`CONTROL`, `CAPTURE_PORTS`, and `PLAYBACK_PORTS` environment overrides continue
to work, and extra command-line options are forwarded to the harness.
