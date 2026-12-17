# HX 1 Baseline on Artemis

Completed on 17 December 2026 before changing calibration, fitting or playback.
[All 50 bank measurements](baseline.csv) and [converter levels](levels.csv) cover 25 successful independent sweeps. The workstation archive is at `/run/media/booky/Ramanujan/Artemis-HX-20261217`. Each successful take has a SHA-256 manifest for its original files. Each On bank has a separate checksum file. Keep these files with the study.

## Setup

Artemis reported OS checkout `3c917c0`, Houston `a0a86fe`, 48 kHz, 32-frame JACK periods and a 106-sample loopback. The installed Guitarix executable SHA-256 starts with `c44ba89cbce10141`. Its build commit was unavailable. The deployed studio, studio worker and bank modules matched LTVIR `0b6bbb5a`. The recorded rig directory contains codec levels, versions and the original song and presets.

The five HX 1 song slots contained the tags Trem, Phase, Chorus, Vibrato and Flanger, in that order. Each recall used the saved MIDI Send exactly once, with channel 2, CC 69, value slot minus one. The logs include TX acknowledgements and each independent pilot. These establish distinct repeatable clocks, but the one-way MIDI connection cannot read the HX display, block settings or snapshot names. Effect labels come from the presets.

L1 was assigned to A but bypassed in all saved scenes. The primary pedal was disabled at 1.14×. Firmware placed VL1 at B pre and VL2 at A pre. Each sweep used Houston's temporary isolated L1 route, a fresh calibration and the unmodified stock fitter. A temporary diagnostic helper retained the pre-trim ADC and actual DAC floats. Temporary wrappers retained the stock files and peak process RSS. Acquisition seconds include setup through start of fit, rounded to the precision of the job creation timestamp. Shared costs appear once. Worker peak is the largest single worker measurement, excluding simultaneous child memory.

## Paired Results

The Off bank is the stock winner. On is a circular [1, 2, 1] / 4 pass over phase, separately per rate and route. Both were rendered through the native direct engine at block size 32 and independently loaded on the pedal. Each On clip and score was generated afresh. Negative On minus Off differences favour smoothing. Missing or inapplicable values are marked NA.

| Snapshot | Pilot Hz | Best stock guitar by profile | Best stock noise by profile |
|---|---:|---|---|
| 1 Trem | 4.500 | Dense −22.53 dB | Detail −25.09 dB |
| 2 Phase | 1.700 | Denser −39.02 dB | Denser −39.05 dB |
| 3 Chorus | 2.700 | Long −29.01 dB | Long −30.64 dB |
| 4 Vibrato | 2.644 | Denser −28.83 dB | Denser −30.54 dB |
| 5 Flanger | 0.600 | Long −3.54 dB | Detail −10.36 dB |

No stock bank met −40 dB held-out noise ESR. The largest smoothing regression on guitar was Quick Chorus (+1.04 dB). Keep Detail as the default. Long Phase had a dropout during the first probe (a970e23c4c0940749a8a19df82e83458) and passed on retry. Long Flanger failed twice after digital gain (9acb3d6c58fa42a3b763081ff2e3ef83, e3686da54c3d4c0da543602c3ac5fda4) and passed on the third attempt. Failed takes are archived separately.

## US-1x2 Control

The rear RCA inputs recorded both Artemis MIX outputs. No US-1x2 send entered acquisition. A temporary Houston audition loaded each bank at 1×, Manual off, full wet. JACK fed the same four seconds of synthetic bass plucks and two seconds of seeded noise into both pre-loop engines with hardware inputs disconnected. The original slots, connections, mute and polarity were restored after each comparison. The first test had a JACK dropout and was discarded. The measured series used real-time priority and a 0.032 peak bass stimulus. This was an electrical test. No human bass listening assessment was available.

For each solo and A minus B, the analysis takes 6.2 seconds including guard time, measures 0.3 seconds of adjacent silence and averages channel powers. The raw residual is 10 log10 of inverted-sum power divided by A power. The corrected result subtracts the corresponding idle powers before dividing. No gain, time or LFO alignment was applied. The dry bypass control measured −45.95 dB raw and −46.17 dB corrected. The capture loopback has a negative main tap. Check the sign and level of the complete transfer before interpreting the loud live residuals as model error. RCA idle noise cannot explain them.
