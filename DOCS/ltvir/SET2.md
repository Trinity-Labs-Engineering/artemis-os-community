# HX 1, Second Set of Effects

17 December 2026 · Artemis L1 · 48 kHz mono capture · US-1x2 stereo output check

Open **My Captures** and look for **Set 2**. Start with Rate 1×, Mix fully wet and Manual off. Use **Dynamix · Lab** for the closer match. **Dynamix · Lower Send** preserves the regular capture for comparison. Houston listed all six new banks and the 63 existing banks after relaunch. The saved presets and song passed checksum verification, and slot 1 was restored.

The saved song used HX 1, HX 2, HX 3.1, HX 4.1 and HX 5.1. Each measurement used the preset's own channel 2 CC 69 value, 0 through 4, and a fresh calibration. The device acknowledged each transmission. The HX MIDI connection provides no block or parameter readback. The names follow the supplied settings and current song entries.

## Standard Detail Test

The first pass used the installed [capture revision](RESULTS.md), a 0 dB send ceiling and Detail for all five slots. No thresholds, effect parameters or defaults were changed. Guitar and noise results are error-to-signal ratios in dB against the physical HX. More negative is better.

| Effect | Rate | Phases × taps | Fit | Guitar | Noise |
|---|---:|---:|---|---:|---:|
| Tremolo | 4.500 Hz | 128 × 1,024 | Gaussian smoothing | −31.19 | −30.65 |
| Phaser | 0.500 Hz | 256 × 1,536 | Circular smoothing | −41.57 | −43.95 |
| FlexoVibe | 2.440 Hz | 128 × 1,536 | Original | −32.38 | −37.66 |
| Dynamix Flanger | 1.457 Hz | — | Click passes disagreed by −2.00 dB | — | — |
| Ring Mod | — | — | Pilot outside the single slow clock model | — | — |

I refit the successful recordings with the original worker and independently rendered the exported banks and both audition clips. On Tremolo, smoothing reduced guitar error by 0.47 dB and noise error by 0.42 dB. The new tremolo had a different envelope at the same speed as the first set. On Phaser, noise improved by 0.38 dB and guitar worsened by 0.04 dB. Both Phaser fits met the −40 dB noise target. FlexoVibe retained the original response. These comparisons isolate fitting on the same audio. They do not compare two physically different calibrations.

[Line 6's model list](https://line6.com/helix-models/?locale=en_US) identifies FlexoVibe as an original model and Ubiquitous Vibe as the Shin-ei Uni-Vibe model. It also lists 122 Rotary and 145 Rotary in stereo, and Triple Rotary in mono and stereo from 3.60. No rotary block or firmware update was tested.

## Dynamix Flanger

At −12 dB send, Detail passed its consistency check but produced only −4.07 dB guitar and −4.74 dB noise with a 1,024 × 1,536 bank. Roughly a fifth of the recorded click energy fell in the second half of the response window. The delayed copies continued into the next click. Lowering the level alone did not fix this.

A fresh standard Long run at 0 dB send covered 4,096 phases and 4,096 taps. Its 725-second sweep completed, but the passes differed by −1.2 dB, outside the fitter’s −3 dB limit. Houston rejected the measurement. It was archived separately.

For **Set 2 · Dynamix · Lab**, a separate workstation fit measured the first moving echo, about 182–496 samples after the direct response. It estimated the path of successive feedback echoes and fit short and long components to the first second of validation noise. The remaining second checked the result. I used the smaller 2,048 × 8,192 grid because it came within 0.05 dB of the denser grid on full-band validation in both takes. The bank was derived from the exact same −12 dB recording as Lower Send. It scored −24.41 dB on guitar and −8.07 dB on new noise. Applying the method to the initial rejected take gave −24.58 and −8.04 dB. The model tracks the musical passage much better, but high frequencies remain a weakness. Both Detail recordings informed development. With the method frozen, the separate Long recording yielded −24.10 dB on guitar and −8.18 dB on noise. Only the Lower Send derivative was installed as Lab.

## Ring Mod

Houston's normal mono detector requires one steady 0.15–12 Hz cycle. The earlier Guitarix study (LTVIR checkout `0b6bbb5a`, `docs/milestones/accuracy-report.md`) used a signed sinusoid and a one-tap software response. Its −145.24 dB nominal white-noise result came from a different device and measurement path. The physical HX pilot showed strong components near 371, 1,280 and 2,931 Hz. Two pilots agreed on the carrier within 0.001 Hz.

**Set 2 · Ring Mod · Lab** came from a separate physical capture with a temporary on-device worker. It resolved the carrier from the repeated probe, fit multiple signed components from irregularly spaced clicks and selected the model using separate validation noise. The single-tone trial scored −13.13 dB on validation. The selected nine-tone bank scored −30.09 dB. Its 24,576 × 512 grid delivered −28.87 dB on guitar and −30.78 dB on unused noise. The 1.483 Hz shown in the bank is an approximate common repeat frequency for the sidebands. The carrier is approximately 1,280 Hz.

Both Lab banks use the standard player at 1×. The diagnostic methods were not added to normal Capture. Other playback rates and long-term phase agreement were not tested.

## Stereo Check and Listening Files

| Set 2 bank | B vs A | Inverted sum vs A | Idle during inverted run |
|---|---:|---:|---:|
| Tremolo | +0.02 dB | +0.85 dB | −95.45 dBFS |
| Phaser | +0.15 dB | −0.04 dB | −92.91 dBFS |
| FlexoVibe | +0.09 dB | +1.61 dB | −92.22 dBFS |
| Dynamix · Lab | −1.13 dB | +0.42 dB | −90.06 dBFS |
| Dynamix · Lower Send | −0.27 dB | +1.83 dB | −91.40 dBFS |
| Ring Mod · Lab | −0.01 dB | −2.74 dB | −92.52 dBFS |

The bypass control measured −45.98 dB raw and −46.32 dB after subtracting idle power. On the six effect runs the correction changed the residual by at most 0.000008 dB. No accepted recording clipped or reported an ALSA overrun. The table shows raw ratios.

In the bass-only excerpts, Ring Mod Lab was 0.04 dB louder than HX and Dynamix Lab was 1.21 dB quieter. The other four differences were within 0.31 dB. Those figures measure level, not how closely the modulation follows the HX. The table above includes the noise probe as well as the bass.

Each run used both rear RCA inputs as recorders. A temporary route sent the same four seconds of synthetic bass and two seconds of noise to each path. The real HX ran on A and each bank ran on B at 1×, Manual off and fully wet. I measured each solo and the polarity-inverted sum, then subtracted the corresponding adjacent idle powers. The oscillators were free-running. A raw live null can remain loud despite a good aligned guitar score. No human listening scores are included.

The [measurement log](set2.csv) records attempts, source IDs, fitted sizes, same-take stock scores and live checks. In the Lab rows, the profile records the requested acquisition slot. The actual experimental phase and tap counts are in N and L. Workstation recordings, per-stage levels, checksums, diagnostic code and A/B WAVs are in `/run/media/booky/Ramanujan/Artemis-HX-20261217-Set2`. In `HX-Set-2-listening.zip` the HX plays first and the capture second. Both parts share one gain.
