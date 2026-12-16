# Artemis host-side switching tests

## Six-scene resource stress fixture

> **Deprecated:** automatic `WORST_CASE` population and fixture validation are
> no longer part of the supported test path. Prepare the switching presets
> manually. The legacy generator instructions below remain for reference.

`populate_worst_case.py` creates the switching-optimisation bank: five sound
presets in the first song and one default sound preset in the second. Each
virtual loop has Houston's one supported NAM pedal, four distinct built-in
effects, dual NAM in its dedicated amp stage and an IR. Across the six scenes,
each engine needs 18 distinct NAMs, six IRs and 24 built-in effects. The loops
use separate runtime graphs; they can reference the same source file bank.

On Artemis, validate against its actual model library and a preset containing
the bench's mixer settings:

```bash
python scripts/preset_switching_test/populate_worst_case.py \
  --template /data/artemis/houston/data/presets/test
```

Add `--write` to create six `WORST_CASE_*` presets, two `WORST_CASE_SONG_*`
songs, and the `WORST_CASE` setlist. Re-running with `--write` atomically
refreshes existing WORST_CASE documents, including dependency files left behind
when an old fixture was deleted through Houston.
The generator requires six different pedal NAMs, 12 different amp NAMs and six
different IRs, checking file contents rather than counting renamed copies.
It preserves the template's mixer levels, configures Bus A/B inputs as 1/2,
uses both virtual loops and bypasses the physical pedals. Use a template with
suitable input/output levels for the bench, then open the generated setlist in
Houston.

All five first-song slots are sound presets. Run the complete fixture from the
computer connected to the XR18:

```bash
cd scripts/qc_testing
./run_preset_switching_worst_case.sh
```

The runner selects the stored `WORST_CASE` setlist through its MIDI CC mapping,
validates the five-plus-one song layout, and measures all 20 directed preset
pairs plus a next-song transition on each traversal. The source of the song
transition rotates through all five presets. Ten traversals give 200 preset
samples and ten song samples; use `--repeats 5` for one complete boundary-source
sweep or `--repeats 100` for release qualification coverage.

Next Song uses PC messages through Houston's Jam invert menu. Tapping the
active preset opens the menu without changing its audio; PC 7 (FS2 press)
then invokes Next Song. The marker is the actual PC 7 send. PC 12 releases
FS2, and FS5 exits the menu after the measurement. This requires the normal
FS2 = Next Song and FS5 = Exit menu assignments. It preserves the source
preset, unlike the old FS2 hold, whose initial press could select slot 2 or
open the menu before its inferred hold timestamp. Initial menu state is
normalised using the first song's five sound slots.

After each setlist load and song navigation, the harness checks the device's
persisted Jam `songId` over SSH before accepting the next song. These bounded
checks run outside the timed capture. Wrong navigation aborts the run and
preserves its audio, rather than calibrating the wrong song under a new label.

The default 1.5-second capture windows expose slow completions; the release
maximum remains 150 ms. Calibration waits a separate one second after each
activation before recording its 200 ms reference. Override this with
`--calibration-settle SECONDS` if the device needs longer. Sustained silence in
any reference history aborts calibration instead of widening the matching
tolerance and reporting later transitions as unmeasurable.

No sound slot is sacrificed for a `Next Song` Utility Preset. The fixture
avoids time-based effects in its four built-in effect slots so delay/reverb
tails do not dominate the steady-state detector. Its bit crusher uses
`downsampling=1` while retaining bit-depth quantisation and its enabled DSP.
The catalogue midpoint of 100.5 samples produces slow beating against the
375 Hz stimulus, which prevents a stable single-period reference. This
fixture setting preserves all 24 built-in effects and all NAM/IR resources.


## Exhaustive relay-network QC (647 presets)

`relay_tones.py` tests the MIDI -> Houston -> firmware -> physical relay path.
The normal QC wrapper now selects this runner. It sends MIDI CC messages through
XR18 MIDI OUT; its HTTP calls only read Houston's MIDI map and applied route.
No routing commands are sent through RPC or UART.

The independent topology oracle enumerates 647 valid states, including 240 with
all five pedals active. L1-L3 may use either bus; L4/L5 are Bus A only. This is
state reachability coverage, not every possible transition between two states.

Six independent sine waves identify Input 1 and L1-L5 returns (251, 347, 461,
593, 733, 887 Hz respectively). Each active send must contain its predecessor's
frequency, and each output must contain the last return frequency on its bus.
Together the seven capture channels uniquely identify every topology. There is
no audio feedback or cumulative gain calibration. Inactive sends must be below
-75 dBFS; active tags must exceed -70 dBFS and dominate other tags by 20 dB.
Clipping, xruns, stale MIDI mappings and unexpected route readback fail the test.

Install the dependencies in the existing test virtual environment:

```bash
cd scripts/preset_switching_test
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The XR18 must route USB playback 1-6 independently to Aux 1-6, and physical
Inputs 2-8 to USB capture 2-8. Aux 1 feeds Artemis Input 1; Aux 2-6 feed L1-L5
returns. Inputs 2-6 receive L1-L5 sends, and Inputs 7/8 receive Outputs 1/2.
Do not mix the source or other returns into the Aux feeds. The XR18 Aux Outputs
routing page supports USB 1-18 directly. Alternatively, the helper backs up the
six Aux routes and sets USB 1-6 as their sources, checking every setting:

```bash
# First connect to the XR18 network. This bench uses iwd:
iwctl station wlan0 connect XR18-65-BE-EF
python3 xr18_routing.py configure /path/to/xr18-before.json --interface wlan0
# After the test, restore its original Aux routes:
python3 xr18_routing.py restore /path/to/xr18-before.json --interface wlan0
iwctl station wlan0 connect "5 Towns"
```

Use the Wi-Fi names appropriate to the bench. `--interface` is useful when the
mixer and wired LAN both use 192.168.1.0/24. The helper validates the raw USB
capture routes before changing any Aux output and refuses to overwrite a backup.
It does not modify preamp gains, phantom power, mixer channels, or MIDI settings.

Defaults use PipeWire's `X18/XR18 Multichannel:capture_AUX1` through `AUX7`
and `playback_AUX0` through `AUX5`. Inspect `jack_lsp` and override with exact
comma-separated `--capture-ports` / `--playback-ports` if needed. Capture order
is L1 Send, L2 Send, L3 Send, L4 Send, L5 Send, Output 1, Output 2.

First populate the device as described below, restart Houston to refresh its UI
MIDI map, and copy `/data/artemis/houston/data/relay-coverage-manifest.json` to
the host. Forward the backend's read-only probes over SSH:

```bash
ssh -N -L 18765:127.0.0.1:8765 dev@192.168.1.208
# In another terminal, from the repository root:
scripts/qc_testing/run_preset_switching_relay_coverage.sh \
  --manifest /path/to/relay-coverage-manifest.json \
  --restore-path /data/artemis/houston/data/presets/test-c/preset.json
```

Use the actual original preset path for `--restore-path`. Tones stop when the
client closes, then the original preset is reloaded through MIDI. Omit the flag
to leave the last measured preset selected. The wrapper automatically uses the
local `.venv` when present; `PYTHON` overrides its interpreter.

Start with `--indices 0,1,2,3,4,5,6,7,8,407,526,635` for wiring calibration.
A full run omits `--indices`. `--settle`, `--measure`, `--timeout`, `--amplitude`
and `--rpc-url` adjust the bench settings. Default amplitude is 0.02 peak.

Each `results/tones_TIMESTAMP/` contains the actual manifest, all 647 expected
signatures (`control.json`), measured tone levels and route readbacks
(`run.json` and `measurements.csv`), numeric margins (`summary.json`),
a short `results.txt`, and raw `.npy` audio for failures. Progress
is checkpointed every ten presets. A subset is explicitly marked non-exhaustive.
Rev-E bypassed L1/L2 route anchors are removed before comparing active orders.

The older attenuation experiment remains available via `relay_test.py` and
`RELAY_METHOD=gains ./relay_test.sh`; it assumes fixture MIDI addresses start
at CC 1,0 and requires a separately generated `relay_control.json`. Use the
manifest-based frequency runner for a device with an existing preset library.

## Setlist and preset transition latency harness (v0.11)

This host-side tool measures the complete path from a MIDI command to the
Artemis outputs reaching the calibrated steady state. It can test either the
current Jam song or a complete stored setlist. For every song it tests every
ordered pair of sound presets and reports:

- Dry/Analog Only -> Virtuals
- Virtuals -> Virtuals
- Virtuals -> Dry/Analog Only
- any Analog -> Analog pairs that are present (reported for completeness)

Utility Presets are not treated as sound-preset destinations. During a setlist
run, the harness uses a song's `Next Song` Utility Preset when present. Otherwise
it opens the Jam invert menu by tapping the active preset, then sends PC 7/12
to invoke Next Song. To establish the initial menu state, the first song needs
a sound preset outside slot 5, and slot 5 must be a sound preset or explicitly
deleted. This supports a two-preset opening song without editing its slots.
`--song-navigation pc-menu` forces this path even if a utility exists in a
later song. It separately reports preset-switch and song-switch
distributions, with both using the same fixed or release timing limits.

The selected setlist itself is loaded through its normal `Load Setlist` MIDI-map
Control Change. No preset or song activation RPC is used. Preset and utility
timestamps are taken immediately before their MIDI send; menu traversal is
timestamped at the FS2 press that invokes Next Song. Results include MIDI transport,
Houston/UI dispatch, song navigation, prepared scene loading, relay engagement,
and audio recovery. Menu setup and cleanup occur outside the timed capture.

## Populate exhaustive relay presets

On Artemis, `populate.py` creates presets `000` through `646`, covering every
firmware-defined L1-L5 Bus A/Bus B topology exactly once. It requires shared
`real-pedals/l1.json` through `l5.json`, and creates its own unity mixer and
explicit virtual-loop-off settings. No hand-created `000` template is needed.
Both buses take Input 1; Bus A feeds Output 1 and Bus B feeds Output 2.

Existing numbered presets are overwritten only if marked as this QC fixture.
Other presets and custom MIDI mappings are retained. The manifest records the
actual creation-order MIDI allocation, including any offset from older presets;
never assume the first fixture is CC 1,0. The fixture can be regenerated safely.

Validate all generated payloads without changing the live data partition:

```bash
python populate.py --dry-run
```

Populate the default `/data/artemis/houston/data` partition:

```bash
python populate.py
```

Use `--data-root PATH` to target another Houston data partition.

## Test-computer wiring

Use the X18/XR18 USB and analogue routing for this bench:

| X18/XR18 port | Connection |
|---|---|
| Input 7 / USB capture 7 | Artemis output L |
| Input 8 / USB capture 8 | Artemis output R |
| Aux output 1 / USB playback 1 | Artemis input A |
| Aux output 2 / USB playback 2 | Artemis input B |
| MIDI OUT | Artemis physical MIDI IN |

The harness opens one duplex PortAudio stream, emits the same in-phase 375 Hz
square wave at the same level on outputs 1 and 2, and captures inputs 7 and 8.
Driving both Artemis inputs allows independent Bus A and Bus B routes to
produce valid baselines. Use `--signal-output` and `--signal-output-b` to
override the two playback channels; `--signal-output-b 0` restores the legacy
single-input stimulus. Turn the monitor level down before the first run: a
square wave is deliberately rich in harmonics.

The Artemis itself does not expose the X18/XR18 in the current setup, so the
real test must be run on the computer to which the mixer is attached. This
directory is ready to use after pulling the repository there.

## Install

Linux and Python 3.10+ are expected. PortAudio development/runtime packages must be installed before `sounddevice` (for Debian/Ubuntu, `sudo apt install libportaudio2 portaudio19-dev`; for Arch, `sudo pacman -S portaudio`). Then:

```bash
cd scripts/preset_switching_test
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python run_test.py list-devices
```

The switching wrappers use this directory's `.venv/bin/python` automatically
when available, falling back to `python3`. Set `PYTHON=/path/to/python` to use
another interpreter; activating the virtual environment is optional when
running `test.sh` or `worst_case.sh`.

## Prepare Houston

1. For a single-song run, load the song in Jam mode. Two to five non-deleted sound-preset slots are required.
2. For a setlist run, save the setlist. Every song needs at least one sound preset, and its default slot must be a sound preset. A `Next Song` Utility Preset is optional; without one, the harness uses PC taps through the Jam invert menu. Initial menu setup requires a sound preset outside slot 5, with slot 5 either a sound preset or explicitly deleted.
3. Set MIDI input to `Thru` (not `Off`) and note its channel. The tool reads the configured channel automatically.
4. Ensure MIDI Program Changes 1-5 directly load preset slots 1-5. A sound slot loads its scene; a Utility Preset slot performs its utility action.
5. Check that SSH works from the test computer. The default is `dev@artemis.local`; the password is requested by SSH if a key is not installed. The harness reuses the first SSH connection during the run.

## MIDI trigger

### Physical MIDI via the X18/XR18 (default)

Connect the X18/XR18's USB MIDI output to Artemis's physical MIDI input. The default sends Program Changes through that interface, so it does not use BLE-MIDI or another USB-MIDI adapter.

```bash
./test.sh
```

Test a complete setlist by name, id, filename, or full device path:

```bash
./test.sh --setlist 'Main Set'
```

The harness resolves that setlist and its songs over SSH, reads its `Load
Setlist` CC from Houston's persisted MIDI map, then performs each full setlist
traversal through MIDI. `--repeats N` means N complete traversals: every
directed sound-preset pair in every song and every adjacent song transition is
therefore sampled N times. `--song-interval` changes the capture window for
song transitions without changing their timing target; it defaults to
`--interval`. `--setlist-wait` controls only the unmeasured readiness pause
after initially loading or restarting the setlist.

For offline development, `example_setlist_manifest.json` documents the
normalised manifest format:

```bash
python run_test.py run --no-remote --manifest example_setlist_manifest.json
```

Offline mode skips SSH discovery; it does not simulate the audio or MIDI
hardware.

`test.sh` selects the proposed release target profile and now defaults to 10
full traversals. This is intended as a practical diagnostic run, but it cannot
qualify a release: use `--repeats 100` to collect the required 100 samples for
every directed preset or song pair. Calling `python run_test.py run` directly
retains the historical fixed 10 ms profile unless `--target-profile release`
is passed.

The stimulus level is adjustable in dBFS peak. For example, use a louder
`-12 dBFS` test signal with:

```bash
./test.sh --amplitude-db -12
```

`--amplitude 0.12` remains available for a linear full-scale value; it is the
default and is approximately `-18.4 dBFS` peak. The previous code actually
used 0.95 despite this documentation; that mismatch is fixed.

`qc_worst_case_no_exp.sh` now selects a smooth 50 Hz harmonic bass-like
stimulus at 0.12 peak. It is a sustained synthetic tone, not a recorded bass
note. `--waveform sine|bass|square`, `--frequency`, and `--amplitude` override
these defaults. The ordinary `test.sh` retains its 375 Hz square waveform for
comparability. Repeat qualification with different pitches, levels and real
decaying notes; a loud square-wave result alone cannot establish pop-free switching.

`--capture-latency high` is the default host recorder buffering. Event alignment
uses the stream/ADC timestamps; this does not change Artemis JACK settings.
Any PortAudio overflow/underflow invalidates pop evidence as well as timing.
Use `--capture-latency low` only when explicitly testing the host capture path.

The default PortAudio device is the connected JACK/PortAudio device `X18/XR18 Multichannel`; this selects the multichannel interface. The default Mido selector is `X18/XR18`, which resolves to its MIDI output endpoint.

### Helix LT baseline

With the Helix LT connected to the same mixer MIDI OUT and audio capture inputs, run:

```bash
./test_hx.sh
```

This uses the same capture, calibration, transition sequence, analysis, and results format as the Artemis test, but does not contact Artemis over SSH. It sends these MIDI messages on channel 1: `CC 69 7` once before calibration, then `CC 69 0`, `CC 69 1`, `CC 69 2`, `CC 69 3`, and `CC 69 4` to select the five snapshots. The supplied `helix_lt_manifest.json` labels those snapshots in the report; set `MANIFEST=/path/to/your-manifest.json` if you want different labels.

If device names differ after reconnecting the X18/XR18, list the detected names and override the wrapper's selectors:

```bash
python run_test.py list-devices
MIDI_PORT='X18/XR18' AUDIO_DEVICE='X18/XR18 Multichannel' ./test.sh
```

`MIDI_PORT` must match exactly one listed Mido output port. `AUDIO_DEVICE` must match exactly one PortAudio device.

### Verify physical MIDI output interactively

`midi_repl.py` is a small interactive sender and non-blocking MIDI-IN monitor for diagnosing the X18/XR18 MIDI ports. It reports the exact ALSA/Mido ports it opens, prints each successfully submitted message, and asynchronously prints every message received on the X18/XR18 MIDI IN while the send prompt remains available. Use the up/down arrow keys to scroll through previously entered MIDI commands. It cannot independently prove that a downstream device received an outgoing message, so use an Artemis-visible command while testing the cable.

```bash
python midi_repl.py
midi> pc 1 1
```

`pc 1 1` means MIDI channel 1, Program Change 1—the direct load command for preset slot 1 used by the switching test. Useful commands are `ports`, `pc CHANNEL PROGRAM`, `cc CHANNEL CONTROL VALUE`, `note CHANNEL NOTE VELOCITY`, `raw BYTE [BYTE ...]`, `clock start BPM`, `clock bpm BPM`, `clock stop`, `status`, and `quit`. Clock-master mode sends MIDI Timing Clock at 24 PPQN in the background and marks every prompt with `CLOCK MASTER` while active. It can also be enabled at launch with `--clock-bpm BPM`; see `../../DOCS/MIDI_CLOCK.md` for the slave bring-up procedure. Use `python midi_repl.py --list-ports` to inspect endpoints, `python midi_repl.py --no-input` to send without monitoring MIDI IN, or `python midi_repl.py --dry-run` to validate outgoing commands without sending them.

### Measure MIDI round-trip latency

To measure the physical MIDI path separately from preset switching, connect the X18/XR18 MIDI OUT to Artemis MIDI IN and Artemis MIDI OUT back to the X18/XR18 MIDI IN. Set Artemis MIDI input mode to `Thru`, then run:

```bash
python midi_repl.py --round-trip
```

This sends `CC 1 127 126` (controller 127, value 126 on MIDI channel 1) ten times, timestamps each matching message in the MIDI-IN callback, and prints per-sample plus min/median/mean/max round-trip latency. It stops on the first timeout so a delayed response cannot be counted as the next sample. Use `--round-trip-count`, `--round-trip-timeout`, and `--round-trip-interval` to adjust the run; the usual `--port` and `--input-port` selectors still choose the mixer endpoints.

On Debian/Ubuntu systems where `python-rtmidi` has no prebuilt wheel, install `libasound2-dev` (and optionally `libjack-jackd2-dev`) before installing `requirements.txt`.

## What the run does

The run:

1. Reads either `objects/jam-state.json` or the selected setlist, every referenced song, and every sound preset over SSH. A preset is classified as virtual when either virtual relay is engaged in its saved firmware route; it is Dry/Analog Only when both virtual relays are bypassed.
2. Starts one 48 kHz duplex X18/XR18 stream and sends the continuous 375 Hz square wave to both Artemis inputs.
3. Before any measured transition, captures every sound preset's steady-state fingerprint. It completes all requested histories for one song and immediately validates every preset on both Artemis outputs before invoking `Next Song`. A bad opening-song baseline therefore aborts before the rest of the setlist is visited. Only after every song passes baseline validation does the measured switching phase begin.
4. Builds an Euler circuit through each song's sound-preset slots. This covers every ordered pair exactly once with adjacent switches: five sound presets require 20 switches rather than 40 setup-and-test switches. One-sound-preset songs have no intra-song pair but still participate in song-transition measurements. Later traversals independently randomise each song's slot order. Each song is repositioned so no unrequested boundary pair enters the statistics, and every actual sequence plus its random seed is recorded in `test_manifest.json`.
5. Traverses the setlist in order for each repetition. After a song's preset pairs, it invokes `Next Song` through a utility slot when supplied, or through the standard PC footswitch gesture otherwise, and measures the transition to the following song's configured default sound preset. Each transition is captured and analysed immediately from its own bounded window, its measured settling time and verdict are printed on the progress line, then its raw callback chunks are released before the next switch. For each channel the analysis first uses phase-insensitive one-period RMS. When levels overlap it uses an RMS-normalised harmonic fingerprint that remains valid across independent-clock phase drift; waveform matching is retained only as a timing diagnostic for phase-only transients. It finds the first point that matches the destination calibration continuously for 3 ms. The overall switch time is the slower of the channels that can distinguish the two presets; both channels must still finish in the correct phase-invariant state.
6. Reads the matching device `prepared_scene.activation` after every command and prints its total and audio-commit timings beside the captured-audio measurement. The full device phase breakdown, activation id and transition id are retained in each JSON result. `UNAVAILABLE` is explicit when a device record cannot be correlated; audio analysis remains independent.
7. Screens the entire retained transition with `multiscale-transient-v3`, including the sample edge at the trigger. Single-sample edges and curvature over 1, 4, 16 and 48 samples at 48 kHz detect abrupt and rounded transients. The background is the 95th percentile of 1 ms peaks in surrounding ±30 ms, excluding the central ±3 ms, with a factor of 3 allowance. Calibration slew is recorded but cannot veto a quieter click; the residual floor is 0.003 rather than 0.05. This is a transient candidate screen, not an audibility classifier. Ordinary plucks can trigger it: use a sustained stimulus or hold a note through the analysis window. `transition_peak_excess` remains separate evidence. Saved-WAV replay recomputes the detector. Rows show `POP: True`, `False`, or `UNMEASURABLE`; JSON includes the method, validity, candidate frame and scale. Invalid, non-finite, silent-channel or capture-fault evidence cannot pass the pop gate. A candidate fails the run even if the source precondition was already invalid.

   The listener-labelled regression fixture in `tests/fixtures/ringing_bass_20261109.*` contains three real no-file-song switches and two no-switch windows during one held bass note. The user confirmed all three switches popped and both gaps were clean. The old detector missed all three; v3 detects all three without flagging either control. This small development set does **not** validate every preset or give an independent false-positive rate.
8. Applies the selected timing profile. The `test.sh` release profile requires 100% qualified, behavior-correct, finite and measurable results; no detected pops; category-specific median/p95/p99/maximum targets; and p95/maximum targets for every directed pair. The live per-command verdict is only the category's hard maximum ceiling—the final aggregate verdict is calculated after the run.

The proposed release thresholds are:

| Transition category | Median | p95 | p99 | Maximum |
|---|---:|---:|---:|---:|
| Virtuals -> Virtuals | 75 ms | 120 ms | 135 ms | 150 ms |
| Virtuals -> Dry/Analog Only | 40 ms | 50 ms | 65 ms | 100 ms |
| Dry/Analog Only -> Virtuals | 70 ms | 100 ms | 110 ms | 125 ms |

Every directed pair must additionally have p95 at or below 125 ms and maximum
at or below 150 ms, based on at least 100 samples per pair. The report did not
define a separate Dry -> Dry distribution target, so those transitions retain
the behavior/measurement requirements and are evaluated by this directed-pair
gate rather than by an invented category threshold.

These are currently applied to command-to-settled-audio time as a conservative,
provisional proxy. The report proposes them for audible cutover; once the
harness gains a distinct cutover detector, the same limits should move to that
metric and full effect maturation should remain separately visible.

The report's runtime-integrity target is not silently folded into this audio
verdict. Local PortAudio stream faults already fail the run, but the archived
Houston log delta is not yet parsed authoritatively for every retry,
recovery/fallback event, scene failure, and device-side XRUN. `results.txt`
therefore marks that separate gate `NOT EVALUATED`; inspect
`houston_logs.tar.gz` before treating an audio PASS as final release approval.

If two presets have indistinguishable output and switching creates no observable transient, there is no honest audio-domain timestamp for the change. Such a pair is marked `unmeasurable` and speed `FAIL`, rather than incorrectly reporting 0 ms. Give those presets audibly distinct virtual configurations if that pair must be timed.

`NOT SETTLED` means a channel was distinguishable but did not reach a sustained
target match during the capture window. Reports distinguish this behavior
failure from `UNMEASURABLE`, which means the signal offered no observable
transition. If either distinguishable output never settles, the overall
display also says `NOT SETTLED`, even when the other output has a valid time.

A single five-preset song has 20 measured transitions plus one positioning
interval per pass. Calibration runs once at the beginning: the default two
histories each take 1.0 seconds to settle plus 0.2 seconds to capture, for
roughly 12 seconds across five presets. A setlist pass adds the corresponding
work for every song, a restart wait, and one measured boundary for each
adjacent song pair.

## Results

Each run creates `results/preset_switching_YYYYMMDD_HHMMSS/` containing:

- `results.txt`: human-readable audio and device transition timings, per-transition pop verdicts, separate scope summaries, per-command ceilings, and the aggregate release-target verdict
- `results.json`: full machine-readable audio/device results, pop diagnostics, thresholds, and combined plus preset/song-scoped summaries
- `test_manifest.json`: setlist/song/preset classification, settings, per-song sequences, device, revision, and UTC period
- `calibration.wav`: the concatenated steady-state reference windows for every tested sound preset
- `capture.wav`: one bounded stereo transition window, selected as the most useful behavior failure, unmeasurable/slow transition, or slowest passing transition
- `transitions/*.wav`: every measured stereo window when `--save-all-transitions` is enabled (the worst-case runner's default); ordinal filenames preserve repeated samples of the same pair
- `houston_logs.tar.gz`: only bytes appended to Houston log files during this run, plus a capture manifest giving original paths and byte offsets
- `traceback.txt` or `houston_logs_ERROR.txt` if an infrastructure failure occurs

Pressing Ctrl-C stops new measurements, finishes capture/log collection, writes
the normal artifacts and partial timing summaries, and exits with status 130.
Both JSON files record `execution_status: "interrupted"` plus planned and
completed transition counts; `results.txt` reports `TEST RESULT: INTERRUPTED`.

With the release profile, the process exits non-zero on setup/signal failure,
anything below 100% qualified/correct/measurable finite results, a missed
category or directed-pair timing gate, or fewer than 100 samples for any pair.
The fixed profile retains the legacy behavior: it exits non-zero when any
qualified command is incorrect, unmeasurable, or above `--target-ms`.

Useful overrides:

```bash
./test.sh --repeats 100 --random-seed 42 --amplitude-db -12
./test.sh --target-profile fixed --target-ms 120
python run_test.py run --target-profile release --interval 1.0 --repeats 100
python run_test.py run --audio-device 7 --signal-output 1 --signal-output-b 2
python run_test.py run --midi-channel 1 --settle-hold-ms 3 --smoothing-ms 0.5
```

The per-transition-type summary reports average, median, p95, p99, and maximum
settled-audio latency. In release mode, `results.txt` follows that summary with
an explicit PASS/FAIL for every category metric, all failed directed pairs,
and the observed samples-per-pair coverage.

Raw audio memory remains bounded independently of `--pair-repetitions`.
With `--save-all-transitions`, each measured window is written immediately;
both JSON files contain a `transition_captures` index with the filename,
sample rate, local trigger/end frames, absolute stream-phase origin, source,
destination, and repetition. This allows every sample to be reanalysed later
without retaining the entire run in RAM. A 105-transition worst-case run with
1.5-second windows needs about 30 MiB for these files. Use
`--no-save-all-transitions` to keep only selected failure evidence and the
representative `capture.wav`.

Do not reduce `--interval` below the time needed by the slowest effect (especially delays/reverbs) to reach a repeatable periodic state.
`qc_worst_case_no_exp.sh` therefore uses 1.5-second preset/song windows and a
3-second setlist readiness wait by default; `QC_INTERVAL_SECONDS`,
`QC_SONG_INTERVAL_SECONDS`, and `QC_SETLIST_WAIT_SECONDS` can override those
bench defaults.

## Offline checks

The sequencing and signal analysis have deterministic unit tests and need no audio hardware:

```bash
python -m unittest discover -s tests -v
python -m py_compile run_test.py measurement.py remote.py triggers.py
```

`example_manifest.json` and `example_setlist_manifest.json` document the
single-song and full-setlist formats accepted by `--no-remote --manifest ...`
for development. A real hardware run should keep SSH enabled so the result
contains current device metadata and Houston log deltas.


### Audit a labelled quiet-input recording

The standard setlist QC wrapper can retain a companion quiet-input sweep after
stimulated calibration, before measuring that song's ordinary timing samples:

```bash
scripts/preset_switching_test/qc_worst_case_no_exp.sh --repeats 1 \
  --save-all-transitions --quiet-pop-song 'Analog Popping' \
  --quiet-pop-labels "$PWD/POPS.md"
```

Run this command from the repository root. The quiet sweep sends zero on the
two XR18 stimulus outputs and saves all directed pairs as float32 audio in
`quiet_songN/`, with command timestamps, pre/post noise levels, detector results,
and an optional copy of the listener table. It restores the exact stimulus
before normal positioning/timing resumes. The device XRUN monitor covers both
passes. Quiet analysis runs after recording stops to avoid starving the host
audio callback. Quiet results are supplemental evidence, not latency measurements or
release qualification; silent-channel checks can still make them unmeasurable.
Labels never feed detection. Table headers such as `6,7,3,4,5` map to Jam slots
`1,2,3,4,5`; both severity 1 and severity 2 count as a reported pop.

`audit_pop_labels.py` compares the existing detector against a saved `POPS.md`
snapshot, with columns interpreted as sources and rows as destinations. It
requires `capture.json` with direct command timestamps, `expected_pops.md`, and
stereo `wet_float32.npy` (preferred) or `wet.wav`. Commands must be at least
2.8 seconds apart, with sufficient steady audio before and after each command.
This is a pop audit, not a quiet-input switching-latency measurement.

```bash
.venv/bin/python audit_pop_labels.py results/quiet_matrix_20261109T124818 /tmp/pop-label-audit.json
```

The output path must be new. Exit status is zero only for complete agreement on
all 20 directed pairs, valid measurements and no capture faults; a mismatch
returns one and still saves the report. The saved 2026-11-09 replay **fails**:
three true positives, 12 false negatives, five true negatives, no false positives.
Audio, detector and label hashes make that failed validation reproducible.


For a **confirmed muted-bass/quiet-input capture** at the validated recording
levels, add `--quiet-input`. This enables `multiscale-transient-v4-quiet` in
addition to the existing edge screen. It measures weighted spectral energy in
the first 500 ms against settled noise from 700 ms onward, retaining a separate
low-frequency thump test. Preset identities and expected labels are never inputs
to detection. Thresholds were developed from the bass-connected recordings;
revalidate them after changing recording gain, routing or the acoustic setup.

```bash
.venv/bin/python audit_pop_labels.py --quiet-input results/quiet_matrix_20261109T130532 /tmp/quiet-pop-audit.json
```

Do not use this mode for playing or generated signals: a note attack or knocked
instrument can resemble a startup transient. Keep such captures as contaminated
evidence rather than silently changing their labels. Quiet analysis needs at
least 1.2 seconds of retained audio; this audit supplies 1.5 seconds. Existing
silent-channel, invalid-audio and capture-fault checks still apply. In particular,
near-silent no-switch windows may remain unmeasurable, not qualified clean.
The normal stimulated/held-note runner retains its existing screen.


For a **single already ringing bass note**, use `--held-note` instead of
`--quiet-input`. The held-note supplement detects new spectral content relative
to the union of the source and destination's sustained spectra. Per-frame
normalisation avoids treating a smooth volume swell as a pop. This supplement
also requires an observed switching gap (at least 3 ms below one percent of
pre-switch power); without it, the existing edge screen remains responsible.
This restriction rejects two older listener-clean sustain windows that spectral
novelty alone incorrectly flagged. It needs at least
300 ms of pre-trigger context and 1.2 seconds after the command; do not repluck
near a switch. These modes are explicit because the same direction can be clean
with quiet input and pop with a note ringing. The normal generated-stimulus
runner is unchanged pending separate validation.

A run may include `listener_labels.json` with an `events` list containing
`source`, `target`, and boolean `pop`. These recording-specific listening labels
override the generic table for that recording. Reports retain `table_expected`,
`label_basis`, and hashes of both label sources, so a changed listening verdict
cannot silently rewrite POPS.md. Full coverage is still required for
`exact_match`; a four-direction cued check cannot pass the 20-direction gate.
