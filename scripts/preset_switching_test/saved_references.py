"""Reconstruct phase-aligned preset references from a stock calibration WAV."""

import json
from pathlib import Path

import numpy as np

from audit_calibration import _read_audio
from measurement import Preset, Reference, build_reference_history


def reconstruct(calibration: np.ndarray, evidence: dict, presets: dict[tuple[int, int], Preset],
                period: int, minimum_rms: float) -> dict[tuple[int, int], Reference]:
    references, groups = {}, {}
    for segment in evidence["segments"]:
        groups.setdefault((segment["songIndex"], segment["slot"]), []).append(segment)
    for key, histories in groups.items():
        histories.sort(key=lambda history: history["history"])
        parts, ranges, frames = [], [], 0
        for history in histories:
            start, end = history["evidenceStartFrame"], history["evidenceEndFrame"]
            if not 0 <= start < end <= len(calibration):
                raise ValueError(f"Invalid calibration bounds for song/slot {key}.")
            samples = calibration[start:end]
            absolute_start = history["phaseOriginFrame"] + history["sourceStartFrame"]
            padding = (absolute_start - frames) % period
            if padding:
                parts.append(np.zeros((padding, calibration.shape[1])))
                frames += padding
            ranges.append((frames, frames + len(samples)))
            parts.append(samples)
            frames += len(samples)
        references[key] = build_reference_history(
            presets[key],
            np.concatenate(parts), ranges, period,
            minimum_rms=minimum_rms,
        )
    return references


def load_calibration(directory: Path, settings: dict, presets: dict[tuple[int, int], Preset]):
    """Load all stock references once and reject a mismatched fixture or stimulus."""
    manifest = json.loads((directory / "test_manifest.json").read_text())
    for key in ("sample_rate", "stimulus_frequency", "stimulus_amplitude",
                "stimulus_waveform", "signal_output_channels"):
        if manifest.get(key) != settings[key]:
            raise ValueError(f"Stock calibration differs in {key}")
    saved = {(s["index"], p["slot"]): Preset(**p)
             for s in manifest["songs"] for p in s["presets"]}
    if saved != presets:
        raise ValueError("Stock calibration preset paths or slot assignments differ")
    if manifest["execution_status"] != "completed" or manifest.get("portaudio_status"):
        raise ValueError("Stock calibration run did not finish with a healthy audio stream")
    evidence = manifest["calibration_evidence"]
    if evidence["channels"] != [7, 8]:
        raise ValueError("Stock calibration return channels differ")
    path = (directory / evidence["file"]).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("Calibration WAV must be inside its saved run directory")
    audio, rate = _read_audio(path)
    if rate != settings["sample_rate"] or audio.shape[1] != 2:
        raise ValueError("Stock calibration WAV has a different rate or channel count")
    histories = {}
    for segment in evidence["segments"]:
        key = (segment["songIndex"], segment["slot"])
        histories.setdefault(key, []).append(segment["history"])
    expected = list(range(1, evidence["historiesPerPreset"] + 1))
    if histories.keys() != presets.keys() or any(sorted(v) != expected for v in histories.values()):
        raise ValueError("Stock calibration has missing or duplicate preset histories")
    refs = reconstruct(audio, evidence, presets, round(rate / settings["stimulus_frequency"]),
                       settings["minimum_rms"])
    if refs.keys() != presets.keys() or any(not np.all(r.signal_ok) or np.any(r.clipped)
                                            for r in refs.values()):
        raise ValueError("Stock calibration is missing a valid stereo reference")
    return refs, evidence, path
