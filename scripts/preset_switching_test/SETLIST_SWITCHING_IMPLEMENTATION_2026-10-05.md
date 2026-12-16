# Setlist switching implementation — 2026-10-05

This implements bounded control-path improvements from
[the 900-switch review](SETLIST_RUN_REVIEW_2026-10-05_900.md). The review remains
the evidence for the original run; no new hardware latency result is claimed.

Changes applied:

- **Reuse compiled scenes across navigation.** Houston retains up to 256
  compiled presets and 256 NAM/IR content identities. Cache entries require
  unchanged source/dependency/resource device, inode, size, modification time
  and change time. Save/rename invalidation removes affected entries; an edit
  racing initial dependency discovery supersedes the preparation. Missing or
  custom-loaded sources are memoized only within the current request.
- **Avoid preparing the same resident pool again.** Candidate song ordering
  and duplicate slots no longer change pool identity. Per-lane pedal order,
  parameters, instance identity and resource stamps remain significant. Reuse
  preserves the confirmed canonical resident template. A different pool,
  replaced resource, dirty runtime graph or partially failed preparation
  requires materialization. `preparedSongScenes.sceneCache` reports hits and
  misses. This is not simultaneous residency of every setlist model.
- **Prioritize audio routes on UART.** Queued route capability, PREPARE,
  COMMIT and legacy route writes run before queued LED/display/ordinary work.
  In-flight commands finish normally, same-thread borrowing stays reentrant,
  and each priority class preserves arrival order. Guarded operations log
  `firmware_uart.route_acquired.queueWaitMs` to distinguish contention from
  firmware response time. Houston still has one ACP client owner.
- **Reuse unchanged Guitarix processing arrays.** Resident bypass changes
  publish their bypass state without rebuilding unchanged chain arrays.
  Insertions, removals and reordering still publish a new chain. Failed plugin
  initialization remains pending and can retry without reinitializing
  established nodes. Hardware mute and existing ramp/lifetime protections
  remain required.
- **Retain attributable diagnostics.** Each prepared activation RPC gets a
  UUID `transitionId` and `acceptedMonotonicNs`, also returned in
  `sceneActivation`. History events inherit that ID, song, slot, revision,
  activation generation and equivalence signature, including both Guitarix
  worker threads. Each event records `monotonicNs`; `audioCommittedMs`
  separates audio-session completion from subsequent control-output work.
  The trace starts at activation RPC acceptance, not MIDI ingress or the
  external audio capture clock.
- **Keep complete engine acknowledgements.** Houston's
  `audio_session.guitarix_scene_timing` records the lane and per-batch
  `acknowledgement.engineAcknowledgements`. Guitarix adds
  `processingTopologyChanged`, `rtStateChanged` and `phaseTimingsMs` for
  validation, parameter application, module commit, chain ramp wait,
  smoother ownership barrier and callback observation. Historical
  `topologyChanged` also counted resident bypass changes; the old 64.1% figure
  therefore does not establish equivalent processing-topology churn.
  `steadyReady: null` and `readinessBoundary: "callback-entry"` explicitly
  preserve the distinction between a control acknowledgement and settled audio.

External preset MIDI keeps its existing order. The archived run contains real
external CC commands; there is no existing per-command ancillary policy that
would justify silently deferring them. The UI already suppresses new cosmetic
LED flushes while preset activation is pending; UART priority addresses queued
contention that remains.

The same-route Guitarix-only path, constant hardware attenuation/software gain
split, native prepared scene pointers and warmed scene crossfades remain future
work. Current Guitarix muted scene transactions rely on firmware protection.
Identical physical route bytes alone cannot safely remove it. This checkout's
firmware branch contains runtime artifacts rather than the gain-ramp sources
or a hardware ramp-completion acknowledgement, so the FA Clean/right-output
gain-settling hypothesis is still unproven.

The targeted Houston run completed 285 tests: 281 passed and the four existing
failures below remained. All 36 Guitarix regression tests passed. Validation
covers cache edits/revisits/invalidation races, partial preparation
failure, UART priority/reentry and ACP integration, scoped trace propagation,
engine acknowledgement retention, and the existing prepared activation and
route safety tests. The Guitarix C++ fixture compiles the production chain
comparison/publication code and exercises repeated bypass, insertion,
reordering, removal and activation failure/retry. Full Guitarix application
compilation is blocked locally by missing build dependencies (intltool-merge,
sassc and Boost headers).

Broader Houston checks also encounter four pre-existing failures, reproduced
with the original HEAD implementations: two catalog-count assertions expect
70/71 effects but this checkout supplies 63, and two recorder-routing tests
construct a Recorder8Bridge without its lock. These unrelated assertions and
fixtures are not changed here.

After building and deploying Houston and Guitarix, repeat the development run:

```bash
./scripts/preset_switching_test/test.sh --setlist FA --repeats 10
```

Retain the review's behavioral and latency thresholds. Compare pool preparation
counts/cache hits, UART queue waits, actual processing topology changes, engine
phase timings and FA Clean/right-channel settling. Callback entry and control
completion must not replace the captured steady-audio metric. Only a passing
development run should advance to the 100-traversal qualification run.
