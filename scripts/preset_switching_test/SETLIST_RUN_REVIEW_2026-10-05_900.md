# Setlist switching review — 900-switch run, 2026-10-05

## Evidence boundary

This review uses only the completed run in
`results/preset_switching_20261005_135825/`: its two JSON reports, audio
evidence, and archived Houston UART history. It does not use results from any
earlier run. Current source was inspected only to turn the observed phase costs
into implementation plans; it was not treated as performance evidence.

The run completed all 900 planned measurements: ten traversals of the 13-song
`FA` setlist. It reported no harness failure, interruption, PortAudio fault,
silent baseline, or clipped baseline. This is a useful development sample, but
ten samples per directed pair do not satisfy the 100-sample release coverage
gate.

## Efficacy of the applied mechanisms

The new mechanisms are behaving correctly according to their own telemetry:

- All 132 adjacent-song activations reported `bankPromoted=true`. That count
  covers the 120 measured setlist boundaries and the 12 calibration
  navigations.
- The log archive contains no `backend.log` delta. In particular, this run
  supplies no evidence of a prepared-song mismatch or other backend error.
- All 284 song-pool preparations avoided fallback. Houston used
  `pool-topological-normalized` 273 times and ordinary `pool-topological` 11
  times.
- All 1,082 applied audio scenes reused the resident JACK graph. There were no
  legacy scene fallbacks and no scene-settle replays.
- Qualified in-song Virtual → Virtual commands were behavior-correct in
  721/721 cases. Of those, 713 were measurable.

That is strong evidence that prepared-bank handoff, pool-order normalization,
resident graph reuse, and the guarded Guitarix scene contract are operationally
sound in this run. The work has removed whole classes of control-path failure;
it has not yet made the common Virtual → Virtual path fast enough.

The remaining song-boundary outcome is weaker than the mechanism telemetry:
of 108 qualified Virtual → Virtual boundaries, 92 were behavior-correct, 65
were measurable, and only 14 met the hard ceiling. Bank promotion therefore
works as a state-management mechanism, but does not by itself prove prompt,
correctly settled audio at the destination.

## Remaining Virtual → Virtual performance

For in-song Virtual → Virtual changes:

| Metric | Observed | Release target |
| --- | ---: | ---: |
| Qualified commands | 721/740 | 100% |
| Behavior-correct | 721/721 | 100% |
| Measurable | 713/721 | 100% |
| Within 150 ms hard ceiling | 588/721 (81.6%) | 100% |
| Median | 113.5 ms | ≤ 75 ms |
| p95 | 165.4 ms | ≤ 120 ms |
| p99 | 175.5 ms | ≤ 135 ms |
| Maximum | 197.7 ms | ≤ 150 ms |

Thirty of 74 directed in-song Virtual → Virtual pairs passed the complete pair
gate. Thirty-seven passed the p95 component and 52 passed the maximum
component. Coverage remains only ten samples per pair.

### The hard-ceiling failures are highly concentrated

Among the 713 finite, behavior-valid in-song measurements, 125 exceeded 150
ms. Of these, 123 targeted `FA Clean`:

- `FA Dist → FA Clean`: 109 samples over 150 ms; pair median 161.3 ms, p95
  177.4 ms, maximum 197.7 ms.
- `GH Clean → FA Clean`: 14 samples over 150 ms; pair median 141.0 ms, p95
  156.5 ms, maximum 173.4 ms.
- Only two other finite samples exceeded 150 ms: one `FA Dist → GH Clean` and
  one `GH Clean → FA Fuzz`.
- The remaining eight speed failures were unmeasurable rather than finite slow
  transitions.

Target-oriented distributions reinforce this result:

| Destination | Valid samples | Median | p95 | ≤ 150 ms |
| --- | ---: | ---: | ---: | ---: |
| FA Dist | 224 | 78.5 ms | 91.4 ms | 224/224 |
| GH Clean | 232 | 108.2 ms | 129.0 ms | 231/232 |
| FA Fuzz | 20 | 130.3 ms | 146.3 ms | 19/20 |
| FA Clean | 237 | 154.1 ms | 174.2 ms | 114/237 |

Fixing FA Clean is therefore the quickest route to eliminating almost every
finite hard-ceiling failure. It is not sufficient for the distribution target:
only 80/713 current samples are at or below 75 ms, and 426/713 are at or below
120 ms. Meeting median and p95 requires a broad reduction in the common path
as well as fixing the FA Clean tail.

### The right output is the limiting path

Across valid in-song Virtual → Virtual transitions:

| Channel | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Left | 91.4 ms | 113.2 ms | 153.1 ms |
| Right | 111.5 ms | 165.4 ms | 197.7 ms |

The right channel settled later in 546 cases, versus 159 for the left; eight
transitions were measurable only on the right. For transitions into FA Clean,
the channel medians were approximately 102.1 ms left and 154.1 ms right. This
asymmetry is too large to treat as general CPU noise.

Every common virtual scene used the same canonical firmware route bytes
(`80/242/192`), but each destination had its own pair of hardware mixer
attenuation targets. The destination counts in route telemetry exactly match
the applied prepared-scene counts. This makes per-bus gain application and
post-commit settling the leading explanation for the right-channel and
FA-Clean-specific cost. It is still a hypothesis: this run has no shared
identifier linking an individual captured waveform to its exact internal
activation event.

## Current latency budget

The 1,130 prepared-scene activations had these medians:

- complete prepared activation: 69.4 ms;
- audio-session portion: 57.9 ms;
- preset MIDI portion: 8.1 ms;
- prepared-scene lookup: 3.1 ms.

The 1,082 applied audio-session scenes had a 54.2 ms median, 67.3 ms p95, and
82.8 ms p99. Only five exceeded 100 ms. Their median phase budget was:

| Phase | Median | p95 |
| --- | ---: | ---: |
| Firmware route prepare | 14.7 ms | 18.6 ms |
| Guitarix stack sync | 22.5 ms | 34.2 ms |
| Output preparation | 6.1 ms | 6.9 ms |
| Firmware route commit | 9.6 ms | 14.5 ms |
| Graph readiness | 0.013 ms | 0.034 ms |

The population median for measured in-song Virtual → Virtual audio was 113.5
ms, roughly 44 ms beyond the median prepared activation. Because events cannot
yet be joined one-to-one, that difference must not be read as an exact phase
measurement. It does show that control-path reduction alone will not explain
the slowest destination behavior.

Resident graph reuse also does not mean stable Guitarix topology. The primary
lane reported `topologyChanged` in 694/1,082 applied scenes (64.1%); the
secondary lane did so in 66/1,082. A typical non-topology-changing scene still
took 20.7 ms to synchronize 25 primary and 11 secondary parameters. Typical
topology-changing batches took roughly 21–25 ms, so removing topology churn is
important for determinism and DSP continuity, but will not alone recover the
full required margin.

## Remaining background cost and jitter

Although pool ordering no longer falls back, song-pool work is still repeated
and occasionally expensive:

- 284 preparations occurred during a 13-song, ten-traversal run;
- median total preparation was 34.0 ms, p95 179.3 ms, maximum 242.9 ms;
- 44 preparations exceeded 150 ms;
- every one of those 44 combined roughly 59–64 ms of selector priming with
  approximately 99–161 ms of stack synchronization;
- the resident layout containing primary `abgate` had a 170.3 ms median over
  33 preparations.

This preparation is not reported as part of each measured audio transition,
but repeated model/selector and stack work can compete for CPU, Guitarix
control locks, and sockets. The results support caching it at setlist scope
rather than rebuilding it as navigation advances.

The UART history also contains 3,248 successful LED operations and 1,082
preset-MIDI text operations. Route timing is normally stable, but its largest
outliers reached 167.1 ms for prepare and 55.7 ms for commit. UART priority and
non-audio work should be audited before treating those as unavoidable firmware
latency.

## Planned changes

### Phase 0 — make the next run attributable

1. **Carry one transition identifier end to end.** Allocate it when Houston
   accepts the incoming MIDI message and include it in prepared activation,
   audio-session, firmware route, Guitarix scene, control-output, and song-pool
   events. Include song, slot, equivalence signature, and a monotonic timestamp.

2. **Expose the Guitarix acknowledgement already available at the RPC
   boundary.** Log per lane: queue wait, validation, parameter application,
   module-list publication, chain-ramp wait, smoother ownership barrier,
   callback-start wait, callback-finish status, selected model, and selector
   hit. Houston currently retains only the aggregate acknowledgement fields.

3. **Distinguish control-ready from steady-audio-ready.** Guitarix currently
   proves that a callback entered the new scene; it explicitly does not prove
   that a stateful processor has reached mature output. Add a diagnostic
   `steadyReady`/crossfade-complete generation without initially making it a
   fatal contract. Correlate that event with the captured settle point.

4. **Record the applied mixer trajectory.** For each bus, log old target, new
   target, update time, and the time at which any hardware or software gain
   ramp reports completion. This is required to prove or reject the leading
   right-channel hypothesis.

### Phase 1 — remove avoidable Houston work from the audible path

1. **Make prepared scenes genuinely precompiled.** During
   `runtime.songScenes.prepare`, produce immutable per-lane flat Guitarix
   batches, canonical route/mixer payloads, control-output deltas, and external
   MIDI work. The activation path should select a prepared record, not rebuild
   pedal objects, deep-copy a pool, resolve identities, and compute a diff.

2. **Defer presentation and non-audio MIDI.** The preset-MIDI phase costs about
   8 ms at the median and currently precedes the audio session. Send LEDs and
   display updates only after audio commit. Mark preset MIDI commands as either
   audio-critical or ancillary: ancillary commands run afterward; critical
   commands start in parallel once the mute guard is owned, with explicit
   failure semantics.

3. **Give route traffic strict UART priority.** PREPARE and COMMIT must jump
   ahead of LED, display, and other cosmetic operations. Coalesce superseded
   cosmetic updates. This targets the rare 50–167 ms UART phase outliers rather
   than the median.

4. **Cache prepared pools for the complete setlist generation.** Build each
   unique song/revision pool and selector table once when the setlist is loaded.
   Bank promotion should reference that immutable cache. Do not rematerialize
   and re-prime it on every traversal. Invalidate only the affected song when
   its revision changes.

### Phase 2 — create a same-route Virtual → Virtual fast path

1. **Separate physical topology from scene gain.** In this run 1,047 virtual
   applications shared the same firmware route bytes but still used full
   guarded PREPARE/COMMIT because their mixer targets differed. Compute a safe
   per-song hardware attenuation floor/ceiling at preparation time, hold that
   hardware route constant during in-song changes, and express preset-relative
   gain in an atomic Guitarix output/bus gain stage.

2. **Validate the gain split as an experiment first.** For this setlist, hold
   the hardware targets constant with enough headroom, reproduce each preset's
   level using Guitarix gain, and rerun ten traversals. The decisive result is
   whether the FA-Clean right-channel median collapses without clipping,
   excess noise, or changed steady-state fingerprints.

3. **Skip the firmware route transaction only after the engine transition is
   proven pop-free.** A same-route switch can become Guitarix-only when the
   engine owns a bounded crossfade and the hardware relay/mute topology is
   unchanged. Keep the existing guarded path for relay changes, analogue
   transitions, errors, and incompatible scenes.

This phase has the largest available control-path saving: route prepare plus
commit currently consume about 24 ms at the median. It also directly tests the
per-bus settling hypothesis instead of merely optimizing around it.

### Phase 3 — turn the resident Guitarix graph into a stable graph

1. **Keep every song-pool processor in the published chain.** A resident,
   bypassed processor should remain an RT pass-through node; changing its
   enabled state must not insert/remove/reorder a module. The normalized pool
   order becomes the one processing topology for the song.

2. **Replace `on_off` topology mutations with click-free bypass state.** Apply
   bypass and parameter state atomically at a block boundary, with a short
   per-node or scene-level crossfade. The target is zero topology changes for
   ordinary prepared Virtual → Virtual switches; the current primary rate is
   64.1%.

3. **Add Guitarix-native prepared scene IDs.** A `prepare_scene` RPC validates
   parameter IDs, resolves model selectors, builds the parameter block, and
   reserves any module state away from the hot path. `commit_scene(scene_id)`
   then publishes one immutable scene pointer at the next callback rather than
   parsing and applying 25–38 primary parameters on every activation.

4. **Coordinate both lanes by generation.** Prepare both Guitarix processes,
   arm them with a common cutover generation/deadline, and acknowledge only
   after both have entered that generation. This removes lane skew as a source
   of the right-channel tail and gives Houston one clear point at which a
   same-route hardware guard may be released.

### Phase 4 — make NAM state ready before it becomes audible

1. **Retain a model bank, not just selector indexes.** The run recorded a
   prepared selector hit in 953 scene applications, so lookup caching is being
   used. Extend this to keep every model required by the prepared song/setlist
   loaded behind stable model IDs and switch an RT-safe pointer rather than
   exercising `loadPath`/`fileList` callbacks at activation.

2. **Preserve independent runtime state per resident model.** Do not reset a
   model's recurrent/delay/smoother state merely because another preset becomes
   audible. A later return can resume from a valid state rather than converging
   from reset.

3. **Warm and crossfade the destination.** For the likely next scene, process
   incoming audio through the destination chain while it is inaudible, then
   perform a short equal-power crossfade. Where prediction is impossible,
   render old and new chains concurrently for a bounded burst after the
   command. Measure CPU headroom before enabling more than one shadow chain.

4. **Make crossfade completion the steady-state event.** The current callback
   entry acknowledgement is correct for lifetime safety but earlier than the
   captured steady output. A bounded 2–10 ms engine-owned crossfade can provide
   an explicit, deterministic completion point and should replace long,
   target-dependent settling wherever CPU allows.

### Phase 5 — close the remaining validity gaps

1. Correlate each of the 22 failed positioning checks with its activation and
   steady-state events. Do not classify the following sample as a Houston
   failure until the log proves whether the requested scene failed or the
   audio classifier missed an otherwise correct state.
2. Treat exact equivalent song-boundary scenes explicitly in telemetry. A
   legitimate equivalent no-op has no honest audio-domain transition time; it
   must remain behavior-verifiable without being confused with a failed
   activation.
3. Audit the three song boundaries that produced retained behavior-failure
   evidence before relaxing any threshold. Bank promotion success is not a
   substitute for correct output audio.

## Proposed acceptance sequence

1. Run ten traversals after each phase. Require zero prepared-song mismatch,
   zero pool fallback, zero legacy Guitarix fallback, zero settle replay, zero
   PortAudio fault, and no regression in behavior correctness.
2. For the same-route fast path, target audio-session median below 30 ms and
   p95 below 45 ms; Guitarix stack-sync median below 8 ms; no full route phase
   on eligible in-song switches.
3. Require every finite transition into FA Clean to be at or below 150 ms and
   right-channel p95 at or below 120 ms before broad qualification.
4. Then require the complete in-song Virtual → Virtual distribution to meet
   median ≤ 75 ms, p95 ≤ 120 ms, p99 ≤ 135 ms, and maximum ≤ 150 ms.
5. Only after the ten-traversal development run is clean, run 100 traversals to
   satisfy directed-pair coverage and evaluate tails.

## Priority summary

The recommended order is: prove mixer/gain settling with better correlation;
move preset MIDI and cosmetic work off the critical path; cache setlist-wide
pool preparation; create a same-route gain fast path; make the resident
Guitarix graph truly topology-stable; then add prepared scene-pointer commits
and warmed NAM crossfades. Micro-optimizing lookup or graph readiness first
would not materially change the result: together they account for only a few
milliseconds, while the run exposes approximately 24 ms of route transaction,
22 ms of stack synchronization, and a large target/channel-specific
post-activation settle cost.

No Houston, Guitarix, firmware, or test implementation was changed in this
pass.
