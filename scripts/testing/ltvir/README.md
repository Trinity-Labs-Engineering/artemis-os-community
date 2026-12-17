# Replaying the HX 1 Study

These tools read a workstation copy of the [study](../../../DOCS/ltvir/BASELINE.md).
They do not switch the HX, change JACK connections or install banks. The original
rig-specific acquisition code, test stimulus and RPC logs are under `rig/method`
and the take directories in the archive.

Use the matching LTVIR environment and its native renderer. From the Artemis
repository root, run the following in Bash. The two evaluation commands make
temporary copies and leave the installed banks alone.

```bash
root=/run/media/booky/Ramanujan/Artemis-HX-20261217
ltvir=../nm2/ltvir
py="$ltvir/.venv/bin/python"
render="$ltvir/build/player/vir-render"
tools=scripts/testing/ltvir
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$py" -m unittest discover -s "$tools"
"$py" "$tools/evaluate.py" "$render" "$root"/hx?-{quick,detail,dense,denser,long} > matrix-refinement.csv
"$py" "$tools/evaluate.py" "$render" "$root"/hx?-gain* > fresh.csv
"$py" "$tools/bus_score.py" "$root/bus/control.wav"
"$py" "$tools/matched.py" "$render" "$root" > matched.csv
```

- `evaluate.py` expects stock recordings. It runs the current Houston refinement
  and scores unused passages. In the gain study, `guitar_db` covers the whole
  mixed passage. `bass_db` and `di_db` split it at four seconds.
- `bus_score.py` requires the sibling ALSA log and timestamped run log. The
  two machines used synchronised clocks. Keep the original timing, lead and
  guard windows. It reports raw stereo power ratios even if a null is too
  close to the idle floor for reliable noise subtraction.
- `matched.py` checks the five saved Detail banks and clips against independent
  native renders, refits the same measurements with the original worker and
  measures the original and revised stereo bus recordings. It expects the
  archive's `hxN-final`, `hxN-detail` and `bus` directories.
- `report.py "$root"` regenerates **and replaces** `baseline.csv` and
  `levels.csv` in the supplied archive. Run it on a working copy. It uses
  `rig/presets/hx-N`, `hxN-profile`, the verified markers, `pair.json` and
  `bus/<bank-id>.json` from the original study.

## Making a New Pair

Enable the [Houston recording diagnostics](../../../src/houston/DOCS/modulation-capture.md#measurement-diagnostics)
and stock mode together. Save a fresh bank with a name ending in `Off`.
Copy its diagnostic directory to the workstation, then copy the installed
`<id>.vir` into it. Copy that bank's `capture.json` to `job.json` beside
`session.json`. Verify all source files against device checksums.

```bash
"$py" "$tools/pair.py" "$render" "$take" > "$take/pair.json"
```

The script verifies the Off scores and both clips first. It creates a new
deterministic On bank in the same directory. Use a fresh copy for another
run. Reusing an existing On bank or passing a refined bank as Off invalidates
the pairing. Scoring and playback use each bank's own recorded phase origin.

## Replaying the Second Set

The [Set 2 study](../../../DOCS/ltvir/SET2.md) includes two experimental banks.
The scripts in `lab` reproduce those recordings outside the normal Houston
worker. They require the same LTVIR environment and renderer as above. The
flanger script assumes this recording's dry latency and echo range. The ring
modulator script needs the clock and irregular click schedule from its own
measurement. Run from the repository root with a fresh scratch directory.

```bash
root=/run/media/booky/Ramanujan/Artemis-HX-20261217-Set2
work=$(mktemp -d)
mkdir "$work/ring"
cp "$root/hx5-carrier"/{session.json,loop-send.wav,loop-return.wav,take-send.wav,take-return.wav} "$work/ring/"
export PYTHONPATH="$PWD/src/houston/bin/capture"
"$py" "$tools/lab/carrier.py" fit "$work/ring" "$ltvir/data/audition/dry-guitar.wav" "$render"
"$py" "$tools/lab/echo_bank.py" "$root/hx4-lower" "$work/echo" "$render"
```

Compare `validation_db`, `test_db` and `guitar_db` in each generated
`scores.json` with `hx5-carrier` and `hx4-echo` respectively. Keep scratch
results separate from the device gallery.
