"""Pure measurement and sequencing helpers for the preset switching harness."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from statistics import fmean, median
from typing import Any, Iterable

import numpy as np


@dataclass(frozen=True)
class Preset:
    slot: int
    name: str
    kind: str
    path: str = ""

    @property
    def kind_label(self) -> str:
        return "Virtuals" if self.kind == "virtual" else "Dry/Analog Only"


@dataclass
class Reference:
    preset: Preset
    template: np.ndarray
    scale: np.ndarray
    tolerance: np.ndarray
    rms: np.ndarray
    peak: np.ndarray
    signal_ok: np.ndarray
    clipped: np.ndarray
    level: np.ndarray
    level_tolerance: np.ndarray
    spectral_profile: np.ndarray
    spectral_scale: np.ndarray
    spectral_tolerance: np.ndarray
    slew_peak: np.ndarray
    history_count: int = 1


def directed_pair_sequence(nodes: Iterable[int]) -> list[int]:
    """Return an Euler circuit containing every ordered distinct pair once."""

    ordered = list(nodes)
    if len(ordered) < 2:
        raise ValueError("At least two presets are required.")
    if len(set(ordered)) != len(ordered):
        raise ValueError("Preset slots must be unique.")

    # A complete directed graph without self-loops is balanced and connected,
    # so Hierholzer's algorithm yields exactly n*(n-1) transitions.
    adjacency = {
        node: list(reversed([candidate for candidate in ordered if candidate != node]))
        for node in ordered
    }
    stack = [ordered[0]]
    circuit: list[int] = []
    while stack:
        node = stack[-1]
        if adjacency[node]:
            stack.append(adjacency[node].pop())
        else:
            circuit.append(stack.pop())
    sequence = list(reversed(circuit))

    expected = {(source, target) for source in ordered for target in ordered if source != target}
    actual = set(zip(sequence, sequence[1:]))
    if len(sequence) != len(expected) + 1 or actual != expected:
        raise RuntimeError("Failed to construct the complete directed-pair sequence.")
    return sequence


def directed_pair_passes(
    nodes: Iterable[int],
    repetitions: int,
    rng: random.Random,
) -> list[list[int]]:
    """Return complete directed-pair passes, randomising passes after the first.

    Keeping each pass as an Euler circuit means the destination of one measured
    transition is the source of the next.  Shuffling a flat pair list would
    require an unmeasured positioning activation before almost every sample.
    """

    ordered = list(nodes)
    if repetitions < 1:
        raise ValueError("At least one directed-pair pass is required.")
    passes = [directed_pair_sequence(ordered)]
    for _ in range(1, repetitions):
        shuffled = list(ordered)
        rng.shuffle(shuffled)
        passes.append(directed_pair_sequence(shuffled))
    return passes


def rolling_rms(values: np.ndarray, frames: int) -> np.ndarray:
    frames = max(1, int(frames))
    if values.shape[0] < frames:
        return np.empty((0, values.shape[1]), dtype=np.float64)
    squared = np.square(values, dtype=np.float64)
    sums = np.vstack(
        [np.zeros((1, values.shape[1])), np.cumsum(squared, axis=0, dtype=np.float64)]
    )
    return np.sqrt(np.maximum(0.0, (sums[frames:] - sums[:-frames]) / frames))


def rolling_spectral_shape(
    values: np.ndarray,
    period_frames: int,
    *,
    hop_frames: int | None = None,
    harmonics: int = 32,
) -> tuple[np.ndarray, int]:
    """Return phase-invariant, RMS-normalised harmonic magnitudes.

    Absolute waveform phase drifts when Artemis and the capture interface use
    independent clocks.  Magnitudes over one tone period retain the nonlinear
    harmonic fingerprint while discarding that unreliable phase.
    """

    samples = np.asarray(values, dtype=np.float64)
    period_frames = max(1, int(period_frames))
    hop = max(1, int(hop_frames or period_frames // 8))
    if samples.ndim != 2 or samples.shape[0] < period_frames:
        channels = samples.shape[1] if samples.ndim == 2 else 0
        return np.empty((0, channels, 0), dtype=np.float64), hop
    windows = np.lib.stride_tricks.sliding_window_view(samples, period_frames, axis=0)[::hop]
    spectrum = np.abs(np.fft.rfft(windows, axis=-1)) / period_frames
    maximum_harmonic = min(max(1, int(harmonics)), spectrum.shape[-1] - 1)
    spectrum = spectrum[:, :, 1 : maximum_harmonic + 1]
    rms = np.sqrt(np.mean(np.square(windows), axis=-1))
    return spectrum / np.maximum(rms[:, :, None], 1e-8), hop


def _spectral_confidence_weights(
    signal: np.ndarray,
    noise: np.ndarray,
) -> np.ndarray:
    """Weight harmonics by how far they stand above calibration uncertainty.

    The old unweighted RMS treated every FFT bin as equally authoritative. A
    disappearing -50 dB even harmonic could consequently outweigh an exact
    match across all audible harmonics. Bins at or below their measured noise
    scale now contribute nothing and reach full weight at four times that
    scale. The transition matcher uses the union of source and target signal,
    so a strong source-only harmonic still rejects an unchanged source.
    """

    confidence = np.abs(signal) / np.maximum(np.abs(noise), 1e-12)
    return np.clip((confidence - 1.0) / 3.0, 0.0, 1.0)


def spectral_pair_weights(source: Reference, target: Reference) -> np.ndarray:
    """Return per-channel harmonic confidence for one directed pair."""

    signal = np.maximum(np.abs(source.spectral_profile), np.abs(target.spectral_profile))
    noise = np.maximum(source.spectral_scale, target.spectral_scale)
    weights = _spectral_confidence_weights(signal, noise)
    # A healthy reference should always have at least its fundamental above
    # the noise scale. Retain a deterministic fallback for pathological but
    # non-empty captures so the matcher never divides by zero.
    empty_channels = np.sum(weights, axis=1) <= 1e-12
    for channel in np.flatnonzero(empty_channels):
        confidence = signal[channel] / np.maximum(noise[channel], 1e-12)
        weights[channel, int(np.argmax(confidence))] = 1.0
    return weights


def _weighted_spectral_rms(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Reduce a [..., channel, harmonic] error array over harmonics."""

    denominator = np.maximum(np.sum(weights, axis=1), 1e-12)
    return np.sqrt(np.sum(np.square(values) * weights, axis=-1) / denominator)


def _validate_calibration_signal(
    preset: Preset,
    levels: np.ndarray,
    history_index: int,
    period_frames: int,
    minimum_rms: float,
) -> None:
    """Reject sustained silence before it becomes reference uncertainty.

    A reference containing a switch mute followed by a healthy destination can
    pass a whole-window RMS check. Learning its variation then makes silence
    and unrelated presets acceptable matches. Require each activation history
    to have signal throughout, allowing brief edges/noise and leaving overall
    low-level verification to the caller's existing signal-health check.
    """

    quiet = levels < minimum_rms * 0.25
    for channel in range(quiet.shape[1]):
        # Four complete stimulus periods distinguish a sustained mute from an
        # isolated rolling-window fluctuation. Do not trim it out: doing so
        # would conceal an unsettled calibration or an actual audio dropout.
        edges = np.diff(np.r_[False, quiet[:, channel], False].astype(np.int8))
        lengths = np.flatnonzero(edges == -1) - np.flatnonzero(edges == 1)
        if lengths.size and int(np.max(lengths)) >= 4 * period_frames:
            label = ("L", "R")[channel] if channel < 2 else str(channel + 1)
            raise ValueError(
                f"Unsettled calibration for S{preset.slot} {preset.name}, "
                f"history {history_index + 1}, output {label}: "
                f"{100.0 * float(np.mean(quiet[:, channel])):.1f}% of period RMS "
                f"windows are below {minimum_rms * 0.25:.6f}, including sustained silence. "
                "Increase --calibration-settle and check for audio dropouts; "
                "this capture cannot be used as a switching reference."
            )


def build_reference_history(
    preset: Preset,
    audio: np.ndarray,
    frame_ranges: Iterable[tuple[int, int]],
    period_frames: int,
    *,
    minimum_rms: float,
    clipping_level: float = 0.995,
    phase_origin_frame: int = 0,
) -> Reference:
    """Build one reference from independently activated calibration histories.

    Feature windows are calculated within each history, never across the gap
    between activations. Combining histories exposes the reference tolerance
    to clock phase, thermal state, and predecessor-dependent steady-state
    variation without synthesising discontinuities at concatenation points.
    """

    samples = np.asarray(audio, dtype=np.float64)
    if samples.ndim != 2:
        raise ValueError(f"Calibration audio for preset {preset.slot} must be two-dimensional.")

    histories: list[tuple[np.ndarray, np.ndarray]] = []
    for raw_start, raw_end in frame_ranges:
        # Slice bounds are not implicitly reflected in ``np.arange`` below.
        # Keep phase aligned with the original stream even when an end frame
        # extends just beyond the immutable capture boundary.
        start_frame = min(len(samples), max(0, int(raw_start)))
        end_frame = min(len(samples), max(start_frame, int(raw_end)))
        history = samples[start_frame:end_frame]
        if history.shape[0] < period_frames * 4:
            raise ValueError(
                f"Not enough calibration audio in one history for preset {preset.slot}."
            )
        histories.append(
            (
                history,
                (np.arange(start_frame, end_frame) + int(phase_origin_frame)) % period_frames,
            )
        )
    if not histories:
        raise ValueError(f"Not enough calibration audio for preset {preset.slot}.")

    segment = np.concatenate([history for history, _ in histories], axis=0)
    phase = np.concatenate([history_phase for _, history_phase in histories])
    template = np.zeros((period_frames, samples.shape[1]), dtype=np.float64)
    for index in range(period_frames):
        rows = segment[phase == index]
        template[index] = np.median(rows, axis=0)

    predicted = template[phase]
    scale = np.maximum(np.sqrt(np.mean(np.square(predicted), axis=0)), minimum_rms)
    normalised_error = np.abs(segment - predicted) / scale
    # The fixed floor tolerates normal interface noise; the data-derived term
    # admits steady modulation while remaining strict about a switch transient.
    tolerance = np.maximum(0.10, np.quantile(normalised_error, 0.995, axis=0) * 3.0)
    rms = np.sqrt(np.mean(np.square(segment), axis=0))
    peak = np.max(np.abs(segment), axis=0)
    signal_ok = rms >= minimum_rms
    clipped = peak >= clipping_level

    # Comparing individual samples of a square wave is very sensitive to tiny
    # input/output clock drift: moving an edge by one frame looks like a large
    # error even though the preset is perfectly steady.  A rolling RMS over one
    # complete period is phase-insensitive and provides a much more reliable
    # feature for presets whose output levels differ.
    history_levels = [rolling_rms(history, period_frames) for history, _ in histories]
    for history_index, levels in enumerate(history_levels):
        _validate_calibration_signal(
            preset, levels, history_index, period_frames, minimum_rms
        )
    period_levels = np.concatenate(history_levels, axis=0)
    level = np.median(period_levels, axis=0)
    level_deviation = np.abs(period_levels - level)
    level_tolerance = np.maximum.reduce(
        (
            level * 0.08,
            np.full_like(level, minimum_rms * 0.10),
            np.quantile(level_deviation, 0.995, axis=0) * 3.0,
        )
    )

    history_shapes = [rolling_spectral_shape(history, period_frames)[0] for history, _ in histories]
    if any(not shapes.shape[0] for shapes in history_shapes):
        raise ValueError(f"Not enough calibration audio for preset {preset.slot} spectral fingerprint.")
    spectral_shapes = np.concatenate(history_shapes, axis=0)
    spectral_profile = np.median(spectral_shapes, axis=0)
    spectral_deviation = np.quantile(
        np.abs(spectral_shapes - spectral_profile[None, :, :]),
        0.995,
        axis=0,
    )
    # Scale each harmonic by measured steady-state variation, with relative and
    # absolute noise floors.  The aggregate tolerance is deliberately learned
    # after that scaling so a single quiet harmonic cannot dominate the match.
    spectral_scale = np.maximum.reduce(
        (
            spectral_deviation * 3.0,
            np.abs(spectral_profile) * 0.03,
            np.full_like(spectral_profile, 0.002),
        )
    )
    reference_weights = _spectral_confidence_weights(spectral_profile, spectral_scale)
    spectral_errors = _weighted_spectral_rms(
        (spectral_shapes - spectral_profile[None, :, :]) / spectral_scale[None, :, :],
        reference_weights,
    )
    spectral_tolerance = np.maximum(0.40, np.quantile(spectral_errors, 0.995, axis=0) * 1.25)
    slew_peak = np.max(
        np.concatenate([np.abs(np.diff(history, axis=0)) for history, _ in histories], axis=0),
        axis=0,
    )
    return Reference(
        preset,
        template,
        scale,
        tolerance,
        rms,
        peak,
        signal_ok,
        clipped,
        level,
        level_tolerance,
        spectral_profile,
        spectral_scale,
        spectral_tolerance,
        slew_peak,
        len(histories),
    )


def build_reference(
    preset: Preset,
    audio: np.ndarray,
    start_frame: int,
    end_frame: int,
    period_frames: int,
    *,
    minimum_rms: float,
    clipping_level: float = 0.995,
) -> Reference:
    """Build a reference from one history (compatibility wrapper)."""

    return build_reference_history(
        preset,
        audio,
        [(start_frame, end_frame)],
        period_frames,
        minimum_rms=minimum_rms,
        clipping_level=clipping_level,
    )


def reference_separation(source: Reference, target: Reference) -> np.ndarray:
    delta = source.template - target.template
    return np.sqrt(np.mean(np.square(delta), axis=0)) / target.scale


def _first_stable_frame(good: np.ndarray, hold_frames: int, search_from: int = 0) -> int | None:
    hold_frames = max(1, int(hold_frames))
    if len(good) < hold_frames:
        return None
    counts = np.convolve(good.astype(np.int32), np.ones(hold_frames, dtype=np.int32), mode="valid")
    candidates = np.flatnonzero(counts[search_from:] == hold_frames)
    return None if candidates.size == 0 else int(candidates[0] + search_from)


def _last_recovery_frame(good: np.ndarray, hold_frames: int, validation_frames: int) -> int | None:
    """Find a stable arrival after every later departure from the target.

    Apply the existing 95% final-state standard throughout the capture, using
    its original validation-window length. Also catch any uninterrupted wrong
    state lasting the switch hold. Isolated sub-hold feature outliers within
    the existing noise allowance do not manufacture a late switch.
    """
    hold_frames = max(1, int(hold_frames))
    if len(good) < hold_frames:
        return None
    # Cumulative sums keep this independent of the 100 ms validation length.
    sums = np.r_[0, np.cumsum(good, dtype=np.int64)]
    hold_counts = sums[hold_frames:] - sums[:-hold_frames]
    sustained = np.flatnonzero(hold_counts == 0)
    validation_frames = min(len(good), max(hold_frames, int(validation_frames)))
    validation_counts = sums[validation_frames:] - sums[:-validation_frames]
    noisy = np.flatnonzero(validation_counts < math.ceil(validation_frames * 0.95))
    search_from = max(
        int(sustained[-1] + 1) if sustained.size else 0,
        int(noisy[-1] + 1) if noisy.size else 0,
    )
    return _first_stable_frame(good, hold_frames, search_from)


def analyse_transition(
    audio: np.ndarray,
    event_frame: int,
    end_frame: int,
    source: Reference,
    target: Reference,
    sample_rate: int,
    period_frames: int,
    *,
    settle_hold_ms: float,
    smoothing_ms: float,
    target_ms: float,
    phase_origin_frame: int = 0,
) -> dict[str, Any]:
    segment = np.asarray(audio[event_frame:end_frame], dtype=np.float64)
    result: dict[str, Any] = {
        "source_slot": source.preset.slot,
        "source_name": source.preset.name,
        "source_type": source.preset.kind_label,
        "target_slot": target.preset.slot,
        "target_name": target.preset.name,
        "target_type": target.preset.kind_label,
        "transition_type": f"{source.preset.kind_label} -> {target.preset.kind_label}",
        "event_frame": event_frame,
        "analysis_end_frame": end_frame,
        "phase_origin_frame": int(phase_origin_frame),
    }
    if segment.shape[0] < max(2, int(sample_rate * settle_hold_ms / 1000.0)):
        result.update(
            correct_switch=False,
            speed_pass=False,
            measurable=False,
            failure="Insufficient captured audio after the switch event.",
        )
        return result

    # Long qualification runs are analysed from bounded capture windows.  The
    # local array starts at zero for each window, while the generated test tone
    # continues at its original stream phase.  Preserve that absolute phase so
    # waveform-based comparisons remain equivalent to one continuous capture.
    phases = (np.arange(event_frame, end_frame) + int(phase_origin_frame)) % period_frames
    predicted = target.template[phases]
    normalised = np.abs(segment - predicted) / target.scale
    smooth_frames = max(1, round(sample_rate * smoothing_ms / 1000.0))
    errors = rolling_rms(normalised, smooth_frames)
    waveform_good = errors <= target.tolerance
    hold_frames = max(1, round(sample_rate * settle_hold_ms / 1000.0))
    final_frames = max(hold_frames, round(sample_rate * 0.100))
    separation = reference_separation(source, target)
    waveform_distinguishable = separation > np.maximum(target.tolerance * 1.25, 0.15)

    levels = rolling_rms(segment, period_frames)
    level_good = np.abs(levels - target.level) <= target.level_tolerance
    level_separation = np.abs(source.level - target.level)
    level_distinguishable = level_separation > 1.25 * (
        source.level_tolerance + target.level_tolerance
    )

    spectral_shapes, spectral_hop = rolling_spectral_shape(segment, period_frames)
    spectral_weights = spectral_pair_weights(source, target)
    spectral_errors = _weighted_spectral_rms(
        (spectral_shapes - target.spectral_profile[None, :, :])
        / target.spectral_scale[None, :, :],
        spectral_weights,
    )
    spectral_good = spectral_errors <= target.spectral_tolerance[None, :]
    spectral_separation = _weighted_spectral_rms(
        (source.spectral_profile - target.spectral_profile) / target.spectral_scale,
        spectral_weights,
    )
    spectral_distinguishable = spectral_separation > target.spectral_tolerance * 1.25

    channel_times: list[float | None] = []
    initial_channel_times: list[float | None] = []
    continuity_channel_times: list[float | None] = []
    channel_measurable: list[bool] = []
    timing_basis: list[str | None] = []
    # Both features use the same forward period window. Expand the sparse FFT
    # decisions onto the RMS grid; the last FFT window covers the final partial
    # hop conservatively. This preserves the existing feature thresholds and
    # catches a later wrong shape even when RMS still matches the destination.
    spectral_at_level_frames = np.repeat(spectral_good, spectral_hop, axis=0)[:len(level_good)]
    continuity_good = level_good & spectral_at_level_frames
    for channel in range(segment.shape[1]):
        search_from = 0
        sample_stride = 1
        if level_distinguishable[channel]:
            channel_good = level_good[:, channel]
            window_frames = period_frames
            measurable = True
            basis: str | None = "period RMS"
        elif spectral_distinguishable[channel]:
            channel_good = spectral_good[:, channel]
            window_frames = period_frames
            sample_stride = spectral_hop
            measurable = True
            basis = "spectral fingerprint"
        else:
            channel_good = waveform_good[:, channel]
            window_frames = smooth_frames
            measurable = bool(waveform_distinguishable[channel])
            basis = "waveform" if measurable else None
        if not measurable:
            bad = np.flatnonzero(~channel_good)
            if bad.size:
                measurable = True
                search_from = int(bad[0])
                basis = "switch transient"
        hold_points = max(1, math.ceil(hold_frames / sample_stride))
        stable = _first_stable_frame(channel_good, hold_points, search_from)
        recovery = _last_recovery_frame(continuity_good[:, channel], hold_frames, final_frames)
        # A rolling feature at index N includes the following window_frames
        # samples, so timestamp its final sample rather than reporting an
        # artificially early settling time.
        initial_time = (
            None
            if stable is None or not measurable
            else (stable * sample_stride + window_frames - 1) * 1000.0 / sample_rate
        )
        recovery_time = (
            None if recovery is None or not measurable
            else (recovery + period_frames - 1) * 1000.0 / sample_rate
        )
        initial_channel_times.append(initial_time)
        continuity_channel_times.append(recovery_time)
        channel_times.append(
            None if initial_time is None or recovery_time is None
            else max(initial_time, recovery_time)
        )
        channel_measurable.append(measurable)
        timing_basis.append(basis)

    waveform_final_frames = min(waveform_good.shape[0], final_frames)
    level_final_frames = min(level_good.shape[0], final_frames)
    spectral_final_points = min(
        spectral_good.shape[0],
        max(1, math.ceil(final_frames / spectral_hop)),
    )
    waveform_final_match = np.mean(waveform_good[-waveform_final_frames:], axis=0) >= 0.95
    level_final_match = np.mean(level_good[-level_final_frames:], axis=0) >= 0.95
    spectral_final_ratio = np.mean(spectral_good[-spectral_final_points:], axis=0)
    spectral_final_match = spectral_final_ratio >= 0.95
    # Level can identify when a transition arrives, but cannot prove the right
    # tone arrived: a missing distortion stage can preserve RMS while changing
    # the harmonics completely. Require both independent-clock-safe features
    # for the final verdict regardless of which feature supplied its timing.
    final_match = level_final_match & spectral_final_match
    healthy = target.signal_ok & ~target.clipped
    correct_channels = final_match & healthy
    correct_switch = bool(np.all(correct_channels))
    measured_times = [value for value in channel_times if value is not None]
    # Some stereo preset pairs are intentionally identical on one output.  A
    # healthy channel that clearly reaches the destination still gives an
    # honest switching timestamp; requiring both channels threw that evidence
    # away and made every grouped average unmeasurable.
    # An unchanged channel may legitimately have no timestamp. A channel that
    # can distinguish these presets but never holds the target is different:
    # its missing upper bound cannot be replaced by the other output's time.
    timing_complete = all(
        not distinguishable or timing is not None
        for distinguishable, timing in zip(channel_measurable, channel_times)
    )
    measurable = bool(measured_times) and timing_complete
    settled_ms = max(measured_times) if measurable else None
    speed_pass = bool(correct_switch and measurable and settled_ms is not None and settled_ms <= target_ms)

    result.update(
        channel_settled_ms=channel_times,
        channel_initial_settled_ms=initial_channel_times,
        channel_continuity_settled_ms=continuity_channel_times,
        settled_ms=settled_ms,
        target_ms=target_ms,
        correct_channels=correct_channels.tolist(),
        correct_switch=correct_switch,
        measurable=measurable,
        speed_pass=speed_pass,
        reference_separation=separation.tolist(),
        level_separation=level_separation.tolist(),
        spectral_separation=spectral_separation.tolist(),
        target_tolerance=target.tolerance.tolist(),
        target_level_tolerance=target.level_tolerance.tolist(),
        target_spectral_tolerance=target.spectral_tolerance.tolist(),
        spectral_active_bin_weight=np.sum(spectral_weights, axis=1).tolist(),
        channel_measurable=channel_measurable,
        timing_complete=timing_complete,
        channel_timing_basis=timing_basis,
        # This is the weaker feature's match ratio, not a pooled percentage
        # that could let a matching level hide a wrong harmonic fingerprint.
        final_match_ratio=np.minimum(
            np.mean(level_good[-level_final_frames:], axis=0), spectral_final_ratio,
        ).tolist(),
        final_match_basis=["period RMS + spectral fingerprint"] * segment.shape[1],
        spectral_final_match_ratio=spectral_final_ratio.tolist(),
        level_final_match_ratio=np.mean(
            level_good[-level_final_frames:], axis=0
        ).tolist(),
        waveform_final_match_ratio=np.mean(
            waveform_good[-waveform_final_frames:], axis=0
        ).tolist(),
    )
    if not correct_switch:
        result["failure"] = "Destination audio did not settle to its calibrated state on both outputs."
    elif not timing_complete:
        result["failure"] = "A distinguishable output did not sustain the calibrated destination through the remaining capture."
    elif not measurable:
        result["failure"] = "Source and destination audio were indistinguishable and no switch transient was observed."
    elif not speed_pass:
        result["failure"] = f"Settling time exceeded {target_ms:.3f} ms."
    return result


def _quiet_startup_pop(audio: np.ndarray, event_frame: int, end_frame: int,
                       sample_rate: int) -> dict[str, Any]:
    """Supplement the edge screen for explicitly quiet-input startup captures.

    Compare onset spectra with the settled output, separately per channel.
    High-frequency weighting rejects low rumble; a separate, less sensitive
    low-band screen retains large thumps. These capture-level thresholds are
    empirical and require revalidation when recording gain/routing changes.
    This is not suitable for played notes or generated test signals.
    """
    samples = audio[event_frame:min(end_frame, len(audio))]
    channels = audio.shape[1]
    valid = len(samples) >= round(sample_rate * 1.2)
    result = {"quiet_pop_valid": valid, "quiet_pop_channels": [False] * channels,
              "quiet_pop_frames": [None] * channels,
              "quiet_pop_thresholds": [0.00005, 0.001],
              "quiet_pop_bands": ["high-weighted", "below-500Hz"]}
    if not valid:
        return result
    size = max(8, round(sample_rate * 1024 / 48000))
    hop = max(1, round(sample_rate * 256 / 48000))
    windows = np.lib.stride_tricks.sliding_window_view(samples, size, axis=0)[::hop]
    power = np.abs(np.fft.rfft(windows * np.hanning(size), axis=2)) ** 2 / size ** 2
    frequencies = np.fft.rfftfreq(size, 1 / sample_rate)
    weights = (frequencies ** 2 / (frequencies ** 2 + 1000 ** 2)) ** 2
    envelopes = np.stack((np.sqrt((power * weights).sum(axis=2)),
                          np.sqrt(power[:, :, frequencies < 500].sum(axis=2))), axis=2)
    # Onset and settled regions deliberately do not overlap: the ~100-ms
    # ringing burst must not raise its own noise allowance as it did in v3.
    onset = envelopes[:round(.5 * sample_rate / hop)]
    settled = envelopes[round(.7 * sample_rate / hop):]
    background = np.quantile(settled, .95, axis=0)
    indices = np.argmax(onset, axis=0)
    peaks = onset.max(axis=0)
    residual = np.maximum(0, peaks - background * np.array([4., 1.5]))
    # Independent absolute and noise-relative floors avoid adding the noise
    # allowance to the absolute floor, which hid quieter repeats.
    detected = residual > np.array([0., 0.001])
    detected[:, 0] &= peaks[:, 0] > result["quiet_pop_thresholds"][0]
    channel_detected = detected.any(axis=1)
    bands = np.argmax(np.where(detected, residual / np.array(result["quiet_pop_thresholds"]), -1), axis=1)
    result.update(quiet_pop_channels=channel_detected.tolist(),
                  quiet_pop_frames=[int(event_frame + indices[c, bands[c]] * hop + size // 2)
                                    if channel_detected[c] else None for c in range(channels)],
                  quiet_pop_residual=residual.tolist(),
                  quiet_pop_background=background.tolist(),
                  quiet_pop_peak=peaks.tolist(), quiet_pop_noise_factors=[4., 1.5])
    return result


def _held_note_startup_pop(audio: np.ndarray, event_frame: int, end_frame: int,
                           sample_rate: int) -> dict[str, Any]:
    """Find new spectral content at a switch during an already ringing note.

    Normalise spectral shape per frame so a smooth level change alone cannot
    trigger this screen. The union of source and destination spectra tolerates
    either preset's sustained harmonics. Requires no replucking near the switch.
    """
    channels = audio.shape[1]
    valid = event_frame >= round(.3 * sample_rate) and min(end_frame, len(audio)) - event_frame >= round(1.2 * sample_rate)
    result = {"held_pop_valid": valid, "held_pop_channels": [False] * channels,
              "held_pop_frames": [None] * channels, "held_pop_threshold": .00005}
    if not valid:
        return result
    # This supplement characterises startup at an observed switching gap.
    # Ordinary evolving bass harmonics without a gap are left to the edge
    # screen; spectral novelty alone falsely flagged listener-clean sustain.
    baseline = np.mean(audio[event_frame-round(.1*sample_rate):event_frame-round(.01*sample_rate)] ** 2)
    bin_size = max(1, round(.001*sample_rate))
    probe = audio[event_frame:event_frame+round(.2*sample_rate)]
    count = len(probe)//bin_size
    power = np.mean(probe[:count*bin_size].reshape(count,bin_size,channels)**2,axis=(1,2))
    quiet = power < max(1e-14, baseline*.01)
    gap = bool(len(quiet) >= 3 and np.any(np.convolve(quiet.astype(int), np.ones(3,dtype=int),mode="valid") >= 3))
    result["held_switch_gap_observed"] = gap
    if not gap:
        return result
    size = max(8, round(sample_rate * 1024 / 48000))
    hop = max(1, round(sample_rate * 128 / 48000))
    def spectrum(samples: np.ndarray) -> np.ndarray:
        windows = np.lib.stride_tricks.sliding_window_view(samples, size, axis=0)[::hop]
        return np.abs(np.fft.rfft(windows * np.hanning(size), axis=2)) ** 2 / size ** 2
    before = spectrum(audio[max(0, event_frame-sample_rate):event_frame-round(.2*sample_rate)])
    stop = min(end_frame, len(audio))
    after = spectrum(audio[stop-round(.5*sample_rate):stop])
    onset = spectrum(audio[event_frame:event_frame+round(.5*sample_rate)])
    before /= np.maximum(before.sum(axis=2, keepdims=True), 1e-16)
    after /= np.maximum(after.sum(axis=2, keepdims=True), 1e-16)
    allowed = np.maximum(np.quantile(before, .95, axis=0), np.quantile(after, .95, axis=0))
    background = allowed * onset.sum(axis=2, keepdims=True)
    frequencies = np.fft.rfftfreq(size, 1/sample_rate)
    weights = (frequencies ** 2 / (frequencies ** 2 + 1000 ** 2)) ** 2
    weights[frequencies < 500] = 0  # Reject low-frequency sidebands of smooth gain ramps.
    residual = np.sqrt((np.maximum(0, onset - 4*background) * weights).sum(axis=2))
    peaks = residual.max(axis=0)
    detected = peaks > result["held_pop_threshold"]
    result.update(held_pop_channels=detected.tolist(), held_pop_peak=peaks.tolist(),
                  held_pop_frames=[int(event_frame + np.argmax(residual[:, c])*hop + size//2)
                                   if detected[c] else None for c in range(channels)])
    return result


def analyse_pop(
    audio: np.ndarray,
    event_frame: int,
    end_frame: int,
    source: Reference,
    target: Reference,
    sample_rate: int,
    *,
    minimum_residual: float = 0.003,
    relative_threshold: float = 0.02,
    window_ms: float | None = None,
    quiet_input: bool = False,
    held_note: bool = False,
) -> dict[str, Any]:
    """Screen for locally exceptional edges and rounded transients.

    Inspect the whole retained transition, including the edge at the trigger.
    First differences catch steps; second differences at 1, 4, 16 and 48
    samples (at 48 kHz) catch band-limited clicks that have little single-sample
    slew. A loud calibration edge is diagnostic, never a veto on a quieter
    transient. Results are candidates for listening, not audibility verdicts.
    quiet_input=True additionally screens startup spectra against settled noise;
    use only for independently confirmed quiet-input captures at calibrated gain.
    """
    if quiet_input and held_note:
        raise ValueError("Choose quiet input or held note, not both")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    audio = np.asarray(audio, dtype=np.float64)
    channels = audio.shape[1] if audio.ndim == 2 else 0
    analysis_end = min(len(audio), int(end_frame))
    if window_ms is not None:
        analysis_end = min(analysis_end, event_frame + round(sample_rate * window_ms / 1000))
    valid = (audio.ndim == 2 and channels > 0 and sample_rate > 0
             and 0 <= event_frame and analysis_end - event_frame >= max(2, round(sample_rate * .02)))
    valid = valid and bool(np.isfinite(audio[max(0, event_frame - sample_rate // 20):analysis_end]).all())
    threshold = np.maximum(minimum_residual,
                           np.minimum(source.rms, target.rms) * relative_threshold)
    result = {
        "pop_detected": False, "pop_channels": [False] * channels,
        "pop_peak_residual": [0.0] * channels,
        "pop_threshold": threshold.tolist(), "pop_frame": [None] * channels,
        "pop_analysis": "multiscale-transient-v3",
        "pop_analysis_valid": bool(valid),
        "pop_verdict": "no-candidate" if valid else "unmeasurable",
        "pop_window_ms": max(0, analysis_end - event_frame) * 1000 / sample_rate,
        "pop_calibrated_slew": np.maximum(source.slew_peak, target.slew_peak).tolist(),
        "pop_calibrated_peak": np.maximum(source.peak, target.peak).tolist(),
    }
    if not valid:
        return result

    measured_rms = np.sqrt(np.mean(np.square(audio[event_frame:analysis_end]), axis=0))
    threshold = np.maximum(minimum_residual,
                           np.minimum(np.minimum(source.rms, target.rms), measured_rms) * relative_threshold)
    result["pop_threshold"] = threshold.tolist()
    signal_present = np.max(np.abs(audio[event_frame:analysis_end]), axis=0) > 1e-4
    result["pop_signal_present"] = signal_present.tolist()
    result["pop_analysis_valid"] = bool(signal_present.all())

    # Include real pre-trigger context. Never pad the neighbourhood with silence:
    # padding artificially lowers the background at the analysis boundaries.
    context_frames = round(sample_rate * .04)
    start = max(0, event_frame - context_frames)
    stop = min(len(audio), analysis_end + context_frames)
    samples = audio[start:stop]
    if not np.isfinite(samples).all():
        result.update(pop_analysis_valid=False, pop_verdict="unmeasurable")
        return result
    bin_frames = max(1, round(sample_rate * .001))
    peaks = np.zeros(channels)
    frames = np.full(channels, event_frame, dtype=int)
    scales = np.zeros(channels, dtype=int)
    for lag in sorted({1, *(max(1, round(sample_rate * t)) for t in (.0000833333, .0003333333, .001))}):
        for order in (1, 2) if lag == 1 else (2,):
            offset = order * lag
            edge = samples[offset:] - samples[offset-lag:-lag]
            if order == 2:
                edge -= samples[lag:-lag] - samples[:-2*lag]
            edge = np.abs(edge)
            if not len(edge):
                continue
            count = math.ceil(len(edge) / bin_frames)
            padded = np.pad(edge, ((0, count * bin_frames - len(edge)), (0, 0)), mode="edge")
            bins = padded.reshape(count, bin_frames, channels).max(axis=1)
            neighbours = np.pad(bins, ((30, 30), (0, 0)), constant_values=np.nan)
            windows = np.lib.stride_tricks.sliding_window_view(neighbours, 61, axis=0)
            surrounding = np.concatenate((windows[:, :, :27], windows[:, :, 34:]), axis=2)
            complete = np.isfinite(surrounding).all(axis=2)
            background = np.empty(surrounding.shape[:2])
            background[complete] = np.quantile(surrounding[complete], .95, axis=1)
            background[~complete] = np.nanquantile(surrounding[~complete], .95, axis=1)
            allowance = np.repeat(background * 3.0, bin_frames, axis=0)[:len(edge)]
            residual = np.maximum(0, edge - allowance)
            center_offset = offset - (lag if order == 2 else 0)
            lo = max(0, event_frame - start - center_offset)
            hi = min(len(edge), analysis_end - start - center_offset)
            if hi <= lo:
                continue
            indices = np.argmax(residual[lo:hi], axis=0) + lo
            values = residual[indices, np.arange(channels)]
            better = values > peaks
            peaks[better] = values[better]
            frames[better] = start + center_offset + indices[better]
            scales[better] = lag
    detected = peaks > threshold
    amplitude = np.maximum(source.peak, target.peak)
    result.update(
        pop_detected=bool(detected.any()), pop_channels=detected.tolist(),
        pop_peak_residual=peaks.tolist(),
        pop_frame=[int(frames[c]) if detected[c] else None for c in range(channels)],
        pop_scale_frames=scales.tolist(),
        pop_verdict=("candidate" if detected.any() else "no-candidate") if result["pop_analysis_valid"] else "unmeasurable",
        pop_local_slew_factor=3.0, pop_local_context_ms=60.0,
        transition_peak_excess=np.maximum(0, np.abs(audio[event_frame:analysis_end]) - amplitude).max(axis=0).tolist(),
    )
    if quiet_input:
        quiet = _quiet_startup_pop(audio, event_frame, analysis_end, sample_rate)
        result.update(quiet, pop_analysis="multiscale-transient-v4-quiet")
        result["pop_analysis_valid"] = bool(result["pop_analysis_valid"] and quiet["quiet_pop_valid"])
        for c, found in enumerate(quiet["quiet_pop_channels"]):
            if found and not result["pop_channels"][c]:
                result["pop_frame"][c] = quiet["quiet_pop_frames"][c]
            result["pop_channels"][c] |= found
        result["pop_detected"] = any(result["pop_channels"])
        result["pop_verdict"] = ("candidate" if result["pop_detected"] else "no-candidate") if result["pop_analysis_valid"] else "unmeasurable"
    if held_note:
        held = _held_note_startup_pop(audio, event_frame, analysis_end, sample_rate)
        result.update(held, pop_analysis="multiscale-transient-v4-held-note")
        result["pop_analysis_valid"] = bool(result["pop_analysis_valid"] and held["held_pop_valid"])
        for c, found in enumerate(held["held_pop_channels"]):
            if found and not result["pop_channels"][c]:
                result["pop_frame"][c] = held["held_pop_frames"][c]
            result["pop_channels"][c] |= found
        result["pop_detected"] = any(result["pop_channels"])
        result["pop_verdict"] = ("candidate" if result["pop_detected"] else "no-candidate") if result["pop_analysis_valid"] else "unmeasurable"
    return result


def grouped_summary(results: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        groups.setdefault(str(result["transition_type"]), []).append(result)

    summary: dict[str, dict[str, Any]] = {}
    for name, rows in groups.items():
        qualified = [row for row in rows if row.get("qualified", True)]
        timings = [
            float(row["settled_ms"])
            for row in qualified
            if row.get("settled_ms") is not None
        ]
        behavior_timings = [
            float(row["settled_ms"])
            for row in qualified
            if row.get("correct_switch") and row.get("settled_ms") is not None
        ]
        summary[name] = {
            "count": len(rows),
            "qualified_count": len(qualified),
            "invalid_count": len(rows) - len(qualified),
            "correct_pass": sum(bool(row.get("correct_switch")) for row in qualified),
            "speed_pass": sum(bool(row.get("speed_pass")) for row in qualified),
            "measurable": sum(bool(row.get("measurable")) for row in qualified),
            "pops": sum(bool(row.get("pop_detected")) for row in rows),
            "average_ms": fmean(timings) if timings else None,
            "median_ms": median(timings) if timings else None,
            "p95_ms": float(np.percentile(timings, 95)) if timings else None,
            "p99_ms": float(np.percentile(timings, 99)) if timings else None,
            "maximum_ms": max(timings) if timings else None,
            "behavior_timing_count": len(behavior_timings),
            "behavior_average_ms": fmean(behavior_timings) if behavior_timings else None,
            "behavior_median_ms": median(behavior_timings) if behavior_timings else None,
            "behavior_p95_ms": (
                float(np.percentile(behavior_timings, 95)) if behavior_timings else None
            ),
            "behavior_p99_ms": (
                float(np.percentile(behavior_timings, 99)) if behavior_timings else None
            ),
            "behavior_maximum_ms": max(behavior_timings) if behavior_timings else None,
        }
    return summary
