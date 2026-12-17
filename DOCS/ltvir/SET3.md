# HX 1 Rotary, Chorus and Retro Reel

17 December 2026 · Artemis L1 · 48 kHz mono · US-1x2 stereo output check

Find the five **Set 3** banks in **My Captures**. Start at Rate 1×, Manual off and Mix fully wet. The Helix blocks are in the stereo category. A single loop return captured one channel. The two RCA inputs recorded the Artemis outputs for comparison. These banks do not reproduce the cabinet's stereo spread or a motor ramp between speeds.

## Results

Guitar and noise are error-to-signal energy ratios in dB, measured by rendering the exported bank at the recorded phase. More negative is better. The two independent clocks use the full elapsed time. Each score covers six seconds of guitar or two seconds of fresh white noise. The noise column measures prediction error, separate from the interface's idle noise.

| Slot | Bank | Motion measured in Hz | Phases × taps | Guitar | Noise |
|---|---|---|---:|---:|---:|
| 1 | Fast Rotary | 6.6681 and 8.6328 | 512 per rotor × 1,024 | −35.84 | −19.96 |
| 2 | Slow Rotary 1 | 0.5331 and 0.5728 | 512 per rotor × 1,024 | −37.40 | −34.00 |
| 3 | Slow Rotary 2 · Lab | 6.1000 | 512 × 2,304 | −32.71 | −28.92 |
| 4 | Chorus · Lab | 0.1695, 1.4480 and 4.6500 | 14,336 × 2,048 | −45.75 | −40.39 |
| 5 | Retro Reel · Lab | 0.10, 2.35 and 6.00 plus irregular flutter | 8,192 × 2,048 | −7.01 | +2.62 |

The prepared song slots HX 1, HX 2, HX 3.1, HX 4.1 and HX 5.1 sent channel 2 CC 69 values 0–4. Artemis acknowledged transmission. There was no Helix parameter readback. I kept the owner's names and saved settings, including 6.10 Hz on slot 3. I excluded the first Fast Rotary attempt after the preset switch, and the cancelled first attempt at slot 3. All five published banks use separate complete recordings.

**Fast Rotary and Slow Rotary 1** were fitted by Houston on Artemis. **Lab** marks workstation fits of measurements made through Artemis. These require the experimental scripts, outside the normal Capture flow. All five use the existing player. I checked the stored scores and both A/B clips against native renders. Probe design and model choices were informed by earlier results, including guitar errors. The fitting code uses the measurement and validation sections. Treat the Lab scores as development results, particularly Chorus, which was refined on the same recording.

## Rotary Capture

The previous Detail detector could not resolve the first two snapshots as a single repeating motion. If that detector rejects an external mono Detail pilot, Houston now looks for two rates supported independently by low-frequency motion and treble harmonics. It measures both with irregular clicks, estimates the rates, and checks several filter sets on validation noise. A separate noise passage and guitar must each beat −12 dB before publication. The two clocks share 56 filters here, with 22,353 and 18,157 active taps across the filters respectively. Rate scales both motions. The displayed rate follows the low rotor.

Both fresh runs used a −9 dB send limit, +15.2 dB return and a 106-sample loop delay. Allow about 2 minutes 27 seconds for each complete recording and fit. The fit took 15.0 and 14.3 seconds respectively and peaked near 230 MiB on Artemis. Replaying the schedules on the workstation reproduced the sends exactly and each score within 0.000002 dB. Across 52 available earlier pilots, the new fallback accepted none. The prior detector accepted 50 and rejected two. Checking the earlier loop recordings also found no change in playback correction.

The original level probe missed a strong bass resonance near 94 Hz. On slot 3 the ADC had headroom but the applied digital gain overloaded the recording. A 42–420 Hz sweep now fits in the level probe's lead-in. A fresh, longer measurement at −12 dB send and +15.5 dB return resolved one rotation. The lab fitter selected 48 harmonics and a 2,304-tap response. The prior recording, rescued offline from the pre-trim ADC, gave −20.37 dB on guitar and −21.48 dB on noise. Both acquisition and fitting changed.

## Chorus

The two moving voices needed three rates. The lab fitter tracked them across irregular and closely spaced clicks, then estimated direct and delayed responses. The result uses a 29.751-second loop and a 120 ms transition at the join. The displayed 0.0336 Hz is the loop frequency. Tracking the longer responses improved the guitar error from −15.22 to −45.75 dB on this take. The short test does not assess the join across repeated loops.

The three usable loop measurements agreed on a signed scale near −2.073. The previous 2× guard reverted to unity, losing both level and polarity. Houston now allows corrections up to 2.25× when the bypass measurement, adjusted for send attenuation, is consistent with a healthy loop. The live check used the corrected bank.

## Retro Reel Repeatability

The time-aligned quiet and loud click templates differed by −49.47 dB. At the tested level the main difficulty was timing. The measured delay had a standard deviation of 9.82 samples. Removing the stable tones and their harmonics left 5.79 samples of variation. Correlations of the remainder at 20, 40 and 60 seconds were −0.094, +0.027 and −0.078. The bank repeats a representative measured 20-second stretch of flutter with a smoothed join. It cannot predict the next random movement. A positive noise error would fail normal Houston capture acceptance.

After freezing the bank, I sent three identical guitar and noise passages to the real Helix, 20 seconds apart. I compared all three Helix pairs and rendered the same input through the saved bank. One common time offset of 1.531 seconds came solely from separate repeated pilot sections. No guitar or test noise was used to align it. The free-phase check uses all nine combinations of three real passes and three equally spaced model starts.

| Median comparison | Guitar ESR | Noise ESR | Guitar STFT distance | Noise STFT distance |
|---|---:|---:|---:|---:|
| Helix against itself | −8.09 dB | +2.48 dB | 0.0437 | 0.2159 |
| Bank against Helix, pilot aligned | −8.07 dB | +2.42 dB | 0.0444 | 0.1963 |
| Bank against Helix, free phase | −3.55 dB | +2.60 dB | 0.1046 | 0.3092 |

The magnitude distances average relative STFT errors at 256, 1,024 and 4,096 samples. The aligned result is close to the Helix's own variation in this small sample. On guitar, the model was 0.01 dB quieter overall. Average band levels differed by at most 0.10 dB from 35 Hz to 11.36 kHz. In the 11.36–17.9 kHz band the model was 4.39 dB quieter, with the reference band already 73 dB below the total. The noise test has stronger high frequencies and showed a 0.38 dB shortfall there. No listening score is implied.

## US-1x2 Output Check

Both rear RCA inputs recorded Artemis. I measured the adjacent idle power separately on each channel and kept the raw stereo ratios. With the effect and model bypassed, the inverted sum was −45.87 dB relative to A, or −46.28 dB after idle subtraction. Each effect run used four seconds of synthetic bass and two seconds of noise on the real HX (A), then the virtual loop (B), then both with Bus B Phase Invert. No post-processing adjusted the level or phase for this test.

| Bank | B relative to A | Inverted sum relative to A | Idle before sum |
|---|---:|---:|---:|
| Fast Rotary | +0.13 dB | −3.86 dB | −89.77 dBFS |
| Slow Rotary 1 | 0.00 dB | −9.50 dB | −88.88 dBFS |
| Slow Rotary 2 · Lab | −0.04 dB | −6.96 dB | −92.96 dBFS |
| Chorus · Lab | −0.09 dB | −1.86 dB | −83.06 dBFS |
| Retro Reel · Lab | +0.02 dB | −5.58 dB | −90.18 dBFS |

The idle correction changed the effect residuals by at most 0.000027 dB. Both channels had usable solo levels. No accepted run clipped or reported an ALSA overrun. Free-running modulation can leave a loud inverted sum even when the aligned guitar error is low. Each measurement restored its saved route.

The [measurement log](set3.csv) includes failed attempts, source IDs and control runs. In Lab rows the profile names the acquisition setting. N and L describe the exported grid. [Replay instructions](../../scripts/testing/ltvir/README.md#replaying-the-rotary-chorus-and-reel-measurements) cover all five banks and the repeat test. The archive at `/run/media/booky/Ramanujan/Artemis-HX-20261217-Set3` contains the raw audio, stage levels, checksums and `HX-Set-3-listening.zip`. Each file plays the Helix first, then 0.75 seconds of silence, then the capture. The mono guitar files use recorded timing. The stereo bass files use the live solos and retain the RCA noise. Each pair shares one gain and 5 ms fades.

## Device Verification

All five final banks passed the offline direct-player screen on Artemis over 9,000 blocks each at 32 frames. The 99.9th-percentile times in slot order were 330, 305, 106, 93 and 108 microseconds. These isolated timings do not guarantee spare capacity in a chain of effects. The accepted bus runs completed without a reported JACK dropout. The largest bass-only level difference in the listening files was +0.32 dB on Chorus.

After Return to Launchpad and relaunch, Houston listed 74 playable banks, including all 69 earlier ones. The five new bank payloads, saved song and preset files passed checksum verification. All five song slots were prepared and HX 1 slot 1 was restored. The temporary measurement workers were removed.
