# Partial setlist switching run review — 2026-10-05

## Scope and confidence

This review uses the interrupted run in
`results/preset_switching_20261005_113208/`, including `results.json`,
`results.txt`, and the archived Houston log delta. The run lasted from
10:32:08 to 10:48:49 UTC and completed 1,468 of 9,000 planned transitions:
16 complete setlist traversals and 28 transitions from traversal 17. It was
stopped manually, so it is useful diagnostic evidence but not a release
qualification run.

The XR18 sent the stimulus through outputs 1 and 2. All 39 song/preset
references passed on both Artemis output channels across two calibration
histories. The lowest reference RMS was 0.01356 and the highest peak was
0.56449, with no clipping. The result is therefore not explained by the old
single-input harness limitation.

Because the old harness did not classify Ctrl-C, this bundle incorrectly has
`failure: null` and lacks complete run metadata. The raw results and timestamps
are intact. The harness change accompanying this report fixes that for future
runs.

## What the audio measurements show

The table below uses only qualified, behavior-correct, measurable transitions
when comparing latency distributions. Counts and ceiling passes use the
harness's release evaluation rules.

| Scope | Commands | Qualified | Correct / qualified | Measurable / qualified | Within ceiling / qualified | Behavior-valid latency median | p95 | max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| In-song preset | 1,272 | 1,167 | 1,141 (97.8%) | 1,134 (97.2%) | 820 (70.3%) | 119.1 ms | 217.9 ms | 370.7 ms |
| Song boundary | 196 | 190 | 161 (84.7%) | 130 (68.4%) | 43 (22.6%) | 155.5 ms | 262.0 ms | 352.2 ms |

Song changes are materially worse than in-song changes: their behavior-valid
median is about 31% higher, their p95 is about 20% higher, and fewer than one
quarter meet the applicable hard ceiling. They also fail behavior/reference
matching much more often.

The most concerning reported song-boundary tails were:

| Boundary | Samples | Reported p95 | Reported max | Validity notes |
| --- | ---: | ---: | ---: | --- |
| Ritz → Certain Romance | 16 | 383.3 ms | 415.1 ms | Some invalid and unmeasurable samples |
| Red Light → Mardy Bum | 16 | 324.9 ms | 442.0 ms | Qualified, but behavior failures occurred |
| Probably Couldn't → Still Take You Home | 16 | 321.3 ms | 352.2 ms | Behavior and measurability failures occurred |
| Riot Van → Red Light | 16 | 299.0 ms | 473.0 ms | Behavior failures occurred |
| Mardy Bum → Vampires | 16 | 286.1 ms | 416.0 ms | Behavior and measurability failures occurred |

Still Take You Home → Riot Van was the only boundary to pass both pair timing
limits in the partial run (p95 119.6 ms, max 140.6 ms). Vampires → Sun Goes
Down produced very low finite timings, but failed validity and therefore should
not be treated as evidence of a fast, correct transition.

The harness also established the requested starting preset in only 158 of 212
positioning checks. That contributed 105 invalid in-song follow-on samples.
This can represent a real activation/state race or a reference-classification
miss; future work should correlate each failed positioning check with Houston's
activation result before attributing all of it to audio switching.

## What Houston reported during the same window

The archived JSONL was filtered to the run's local device time window
(11:32:08–11:48:50 BST), so older rotated records are excluded.

- 1,733 prepared-scene activations were logged: 1,659 applied and 74
  equivalent no-ops. Their average total RPC path was 88.7 ms and maximum was
  885.4 ms; 149 exceeded 150 ms. Audio-session work averaged 74.8 ms and
  reached 854.1 ms, while MIDI work averaged 9.6 ms and reached 76.2 ms. This
  indicates that the audio path, rather than MIDI transport alone, dominates
  the long tail.
- The 1,659 audio scene timings averaged 72.7 ms and reached 843.5 ms.
  Stack synchronization averaged 35.9 ms and reached 762.1 ms; route prepare
  and route commit averaged 18.0 ms and 12.2 ms respectively. The resident
  graph was reported reused in every event, but the primary scene reported a
  topology change in 1,567 events (94.5%).
- Houston performed 450 song-pool preparations. The primary pool used
  `active-order-fallback` because of `pool-order-constraints-cycle` in 415
  cases (92.2%). Pool preparation averaged 56.8 ms, reached 301.0 ms, and
  exceeded 150 ms 52 times. These events are not one-to-one with measured song
  boundaries, but they can consume resources around setlist navigation.
- `backend.log` contains 14 `prepared song mismatch` errors. The common shape
  is that activation requested the next song while the prepared bank still
  identified the previous song. The UI has a refresh-and-retry path for this
  condition, so these errors can turn a nominally preprepared transition into
  another prepare/activate sequence.

These are correlations, not a proof that any one internal phase caused a
specific captured audio sample: the current logs do not carry the harness
transition index or a shared correlation identifier.

## Recommended Houston work, in priority order

1. **Make adjacent-song activation and bank promotion atomic.** An adjacent
   scene is already available to the current bank. After it activates, promote
   or hand off that prepared state to the destination song without exposing a
   window in which the next activation sees the previous bank. Generation-aware
   compare-and-swap semantics would be preferable to the current mismatch,
   refresh, prepare, and retry path.

2. **Remove song-pool ordering cycles from the fast path.** Capture the exact
   conflicting order constraints for each song and either produce one stable
   canonical topology, keep prebuilt resident layouts per distinct ordering
   signature, or reject/normalise incompatible preset layouts at preparation
   time. The important outcome is that navigation does not repeatedly fall
   back to active order and rematerialise topology.

3. **Investigate why primary topology changes despite resident graph reuse.**
   The 94.5% topology-change rate suggests that most activations still perform
   structural stack work. Separate true add/remove/reorder operations from
   enable/parameter deltas, then keep unchanged utility and bypassed nodes out
   of stack synchronization. The 762 ms stack-sync tail is the largest logged
   internal outlier.

4. **Move preparation and presentation work away from the audible deadline.**
   Complete next-song pool/model/selector preparation before accepting the
   navigation command. Defer LED/text refresh and other non-audio work until
   the route and both audio stacks report ready, or isolate it so it cannot
   contend with the audio processes.

5. **Add end-to-end transition correlation.** Attach one identifier to the
   incoming MIDI event, utility action, adjacent-song activation, bank
   preparation, route phases, stack synchronization, and final audio-ready
   event. The harness can then archive and evaluate retry/fallback counts per
   measured transition instead of treating runtime integrity as unevaluated.

6. **Retest in two stages.** Use the new 10-traversal wrapper default while
   iterating, requiring zero prepared-song mismatches and zero unexpected pool
   fallbacks before comparing latency. Then run 100 traversals for release
   coverage. Preserve per-boundary distributions: the current data shows that
   a setlist-wide aggregate can hide large differences between song pairs.

No Houston implementation was changed as part of this review.
