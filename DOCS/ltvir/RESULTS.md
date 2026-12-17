# HX 1 Modulation Capture Results

17 December 2026 · Artemis · L1 · mono 48 kHz

Open **My Captures** and look for **Matched**. The five new banks use Detail at the measured rates. In the editor, start at Rate 1×, Mix fully wet and Manual off. The saved HX 1 song still uses its original settings. The separate Off and On banks reproduce the [original baseline](BASELINE.md).

## What Changed

1. **Check the pedal at more than one level.** On baseline Detail, an 18 dB send increase gave Flanger only 15.42 dB more peak and 16.32 dB more RMS. The other four were within 0.4 dB of linear. After a step of at least 12 dB, losses above 1.5 dB peak and 1 dB RMS together trigger a new probe 6 dB above the low reference and 3 dB extra headroom. This detects level dependence even with a clean ADC. It cannot identify the internal cause.
2. **Choose a fit on validation audio.** Keep the original grid and response length. Compare the original, two degrees of circular phase smoothing and a short common correction filter. The filter sees only the first second of validation noise. Require improvement in both halves and the full passage, with at least 0.5 dB on the second half for the filter or 0.1 dB for smoothing. Keep the original if uncertain. Only the original fitter selects grid size. The independent test noise and guitar have no vote.
3. **Match the physical and virtual paths.** The bypass loop measured about −6.74 dB and inverted polarity. Each new bank uses two timing bursts to estimate the signed transfer including the actual send. Houston removes that transfer and the digital return gain from playback when the bursts agree. It keeps the two saved clips at their common recording level. There is no preset-specific EQ, LFO alignment or change to old banks.

## Independent Device Captures

| Song slot | Chosen fit | Stock guitar | Matched guitar | Stock noise | Matched noise |
|---|---|---:|---:|---:|---:|
| HX 1 · Trem | Original | −21.41 | −21.41 | −25.23 | −25.23 |
| HX 2 · Phase | Circular smoothing | −38.92 | −39.57 | −38.04 | −38.50 |
| HX 3 · Chorus | Original | −27.42 | −27.42 | −29.02 | −29.02 |
| HX 4 · Vibrato | Circular smoothing | −28.01 | −28.22 | −29.73 | −29.97 |
| HX 5 · Flanger | Response correction | −12.21 | −24.87 | −16.13 | −18.02 |

The [device results](matched.csv) include bank IDs, native replay checks, timings, peak fit-worker memory and stereo bus readings. ESR in dB is 10 log10 of residual energy divided by reference energy. More negative is better. Each same-take comparison refits the new recording with the original fitter, holding acquisition fixed. Comparing a new bank to the corresponding baseline Detail Off also includes calibration and take-to-take variation.

The new checks added 1.05–2.95 seconds of Pi fitting time, with a median of 1.45 seconds. The whole fit took 8.89–12.47 seconds and peaked at 176–185 MiB in the worker process, excluding the renderer. Recording through the start of fit took 132–133 seconds on slots 1–4 and 142 seconds on Flanger, including an extra eight-second level probe. No bank met the upstream −40 dB held-out noise target. Phase came closest.

On the standard guitar passage, Flanger improved from −3.49 dB on baseline Detail Off to −24.87 dB on the new recording. Of that 21.38 dB difference, 12.65 dB came from the fitter on exactly the same new take. The rest includes the change of operating level and a different physical recording. The other four effects showed much smaller changes. Trem and Chorus retained the original fit on the final takes.

## Checks Across Sizes and New Audio

- [All 25 original sweeps](matrix-refinement.csv) were reprocessed offline. Median paired error fell 0.27 dB on noise and 0.20 dB on guitar. The largest reductions were 3.65 and 9.61 dB respectively. No increase exceeded 0.000001 dB. Eight fits stayed stock, six used circular smoothing, six Gaussian smoothing and five the response correction. These takes informed development.
- [Twelve additional Detail sweeps](fresh.csv) used independent test noise with seeds 180003–180005 and a six-second passage of eight synthetic bass notes followed by seconds 6–8 of the guitar DI. The table's guitar columns refer to the combined passage. Bass and DI also have separate columns. At least one new take covered each slot. Flanger accounts for eight of the twelve, so pooling all rows would overstate the general gain.
- On Flanger, the same-take filter gain on the three −12 dB repeats was 12.56–12.71 dB on the combined passage. Median bass and DI errors after correction were −23.50 and −24.68 dB. The three 0 dB and three −12 dB runs were interleaved. The repeat ranges below show why the lower send is useful. The two single-run levels are exploratory.

| Flanger send | Takes | Stock mixed ESR | Refined mixed ESR | Refined noise ESR |
|---|---:|---:|---:|---:|
| 0 dB | 3 | −2.85 | −10.95 (−10.98 to −10.78) | −14.06 |
| −6 dB | 1 | −6.64 | −18.94 | −16.17 |
| −12 dB | 3 | −11.50 | −24.20 (−24.29 to −24.02) | −14.90 |
| −18 dB | 1 | −17.37 | −17.37 | −15.81 |

All values are dB, with medians for repeated runs. The calibrated final Flanger take chose −12 dB send and +23.6 dB return without using its name or MIDI value. Its raw peak was −27.74 dBFS and the trimmed peak was −4.14 dBFS. No ADC samples clipped.

A click-based clock adjustment helped Long Vibrato by 3.34 dB on guitar but made Quick Trem and Quick Phase about 0.35 dB worse. Shrinking noisy phase harmonics cleared both validation margins on only one of 37 takes. Neither experiment is enabled. The baseline also ruled out unconditional smoothing, which worsened Quick Chorus guitar error by 1.04 dB.

## Stereo Output Check

Median absolute B versus A level mismatch fell from 2.50 dB on the original Detail Off banks to 0.11 dB on the Matched banks. All five are within 0.18 dB. The median inverted-sum residual fell from +5.69 to +2.31 dB relative to A. The sum remained louder than A in all five cases, so these measurements do not establish transparent reproduction. Subtracting idle power changed each of the ten readings by less than 0.00001 dB.

| Slot | Original B vs A | Matched B vs A | Original A − B vs A | Matched A − B vs A |
|---|---:|---:|---:|---:|
| Trem | −0.53 | +0.06 | +5.05 | +1.61 |
| Phase | +2.01 | −0.18 | +5.24 | +1.44 |
| Chorus | +4.25 | +0.11 | +8.08 | +2.94 |
| Vibrato | +4.20 | +0.14 | +5.98 | +3.02 |
| Flanger | +2.50 | +0.09 | +5.69 | +2.31 |

All values are unadjusted dB ratios across the same passage. The raw stereo peak stayed below clipping on every accepted run.

The US-1x2 recorded only the two rear RCA inputs. Each measurement includes solo A, solo B and the polarity-inverted sum, using the same synthetic bass and noise input. The analysis subtracts adjacent idle power from each measured power before forming the corrected ratio. It withholds that estimate near the noise floor. The dry bypass control was −45.95 dB raw and −46.17 dB corrected. Independent LFO phases, latency and rate drift still affect live cancellation. Use the aligned held-out scores for model fidelity.

## Limits and Reproduction

The HX received the stored MIDI messages with TX acknowledgements. Effect names come from the preset tags. The one-way connection could not verify the HX display, block settings or meters. HX levels were left alone. No short patch cable, external preamp or HX bypass comparison was available. Bass testing used repeatable electrical signals. A player has yet to assess attack, trough noise and tone by ear.

The [baseline](BASELINE.md) documents three failed starts. Two more gain-study attempts and one final calibration had dropouts and were retried. Failed attempts were retained separately and excluded from the scores.

The [replay instructions](../../scripts/testing/ltvir/README.md) describe the native checks and raw archive layout. The workstation archive is at `/run/media/booky/Ramanujan/Artemis-HX-20261217`. Its `HX-1-listening.zip` contains guitar and stereo RCA bass A/B files, HX first, capture second, with the same gain on both parts. The raw takes, study-only banks and failed attempts remain in the archive. The device keeps the original library, 50 baseline banks and five Matched banks.
