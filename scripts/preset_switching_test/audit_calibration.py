#!/usr/bin/env python3
"""Audit saved switching references without changing a run or its verdicts."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any
import wave

import numpy as np

from measurement import (
    Preset,
    _validate_calibration_signal,
    build_reference_history,
    rolling_rms,
)


def _read_audio(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as source:
        if source.getsampwidth() != 2 or source.getcomptype() != "NONE":
            raise ValueError("Calibration evidence must be the harness's 16-bit PCM WAV.")
        channels, sample_rate = source.getnchannels(), source.getframerate()
        audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    return audio.reshape(-1, channels).astype(np.float64) / 32768.0, sample_rate


def _reference_summary(reference: Any) -> dict[str, Any]:
    return {
        "rms": reference.rms.tolist(),
        "peak": reference.peak.tolist(),
        "level": reference.level.tolist(),
        "level_tolerance": reference.level_tolerance.tolist(),
        "waveform_tolerance": reference.tolerance.tolist(),
        "spectral_tolerance": reference.spectral_tolerance.tolist(),
        "signal_ok": reference.signal_ok.tolist(),
        "clipped": reference.clipped.tolist(),
    }


def audit_saved_run(run_dir: Path, minimum_rms: float | None = None) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "test_manifest.json").read_text(encoding="utf-8"))
    evidence = results.get("calibration_evidence") or manifest.get("calibration_evidence")
    if not evidence or not evidence.get("segments"):
        raise ValueError("This run has no saved calibration histories to audit.")
    audio_path = (run_dir / evidence.get("file", "calibration.wav")).resolve()
    if not audio_path.is_relative_to(run_dir):
        raise ValueError("Calibration evidence must be inside the saved run directory.")
    audio, sample_rate = _read_audio(audio_path)
    frequency = float(manifest["square_wave_frequency"])
    if not math.isfinite(frequency) or frequency <= 0:
        raise ValueError("The saved stimulus frequency must be positive and finite.")
    period_frames = round(sample_rate / frequency)
    if period_frames < 1:
        raise ValueError("The saved stimulus frequency exceeds its sample rate.")
    rms_source = "override" if minimum_rms is not None else "manifest"
    if minimum_rms is None:
        if "minimum_rms" not in manifest:
            rms_source = "harness default (not recorded by this run)"
        minimum_rms = float(manifest.get("minimum_rms", 0.01))
    if not math.isfinite(minimum_rms) or minimum_rms <= 0:
        raise ValueError("minimum-rms must be positive and finite.")

    groups: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for segment in evidence["segments"]:
        key = (int(segment["songIndex"]), int(segment["slot"]))
        groups.setdefault(key, []).append(segment)

    presets: list[dict[str, Any]] = []
    for (song_index, slot), histories in sorted(groups.items()):
        histories.sort(key=lambda row: int(row["history"]))
        preset = Preset(slot, str(histories[0]["name"]), "virtual")
        row: dict[str, Any] = {
            "song_index": song_index,
            "song_name": histories[0].get("songName"),
            "slot": slot,
            "name": preset.name,
            "histories": [],
        }
        reconstructed: list[np.ndarray] = []
        frame_ranges: list[tuple[int, int]] = []
        reconstructed_frames = 0
        for history in histories:
            start, end = int(history["evidenceStartFrame"]), int(history["evidenceEndFrame"])
            if not 0 <= start < end <= len(audio):
                raise ValueError(f"Invalid evidence bounds for song {song_index}, S{slot}.")
            samples = audio[start:end]
            levels = rolling_rms(samples, period_frames)
            if not len(levels):
                raise ValueError(f"Calibration history for song {song_index}, S{slot} is too short.")
            history_row: dict[str, Any] = {
                "history": int(history["history"]),
                "evidence_start_frame": start,
                "evidence_end_frame": end,
                "duration_ms": len(samples) * 1000.0 / sample_rate,
                "channels": [],
                "errors": [],
            }
            for channel in range(samples.shape[1]):
                rms = float(np.sqrt(np.mean(samples[:, channel] ** 2)))
                peak = float(np.max(np.abs(samples[:, channel])))
                history_row["channels"].append({
                    "output": ("L", "R")[channel] if channel < 2 else str(channel + 1),
                    "rms": rms,
                    "peak": peak,
                    "signal_ok": rms >= minimum_rms,
                    "period_rms_minimum": float(np.min(levels[:, channel])),
                    "period_rms_median": float(np.median(levels[:, channel])),
                    "period_rms_maximum": float(np.max(levels[:, channel])),
                    "quiet_fraction_below_minimum_rms": float(np.mean(levels[:, channel] < minimum_rms)),
                })
                # Run the live validator for each output so one bad channel
                # cannot hide the other. Other outputs are marked audible only
                # in this temporary validation array; no evidence is changed.
                single_output = np.full_like(levels, minimum_rms)
                single_output[:, channel] = levels[:, channel]
                try:
                    _validate_calibration_signal(
                        preset, single_output, history_row["history"] - 1,
                        period_frames, minimum_rms,
                    )
                except ValueError as exc:
                    history_row["errors"].append(str(exc))
            row["histories"].append(history_row)

            # WAV segments were packed together for storage. Reinsert at most
            # one period of padding so each segment retains its original phase
            # without rebuilding minutes of discarded setup audio.
            original_start = int(history["phaseOriginFrame"]) + int(history["sourceStartFrame"])
            padding = (original_start - reconstructed_frames) % period_frames
            if padding:
                reconstructed.append(np.zeros((padding, audio.shape[1])))
                reconstructed_frames += padding
            frame_ranges.append((reconstructed_frames, reconstructed_frames + len(samples)))
            reconstructed.append(samples)
            reconstructed_frames += len(samples)

        try:
            reference = build_reference_history(
                preset, np.concatenate(reconstructed, axis=0), frame_ranges,
                period_frames, minimum_rms=minimum_rms,
            )
            row["reconstructed_reference"] = _reference_summary(reference)
            row["valid"] = bool(np.all(reference.signal_ok) and not np.any(reference.clipped))
            if not row["valid"]:
                row["error"] = "Reference fails the live signal-level or clipping check."
        except ValueError as exc:
            row["valid"] = False
            row["error"] = str(exc)
        originals = results.get("calibration", {})
        original = originals.get(f"song{song_index}:slot{slot}", originals.get(str(slot)))
        if original is not None:
            row["original_reference"] = original
        presets.append(row)

    return {
        "run_directory": str(run_dir),
        "evidence_file": str(audio_path.relative_to(run_dir)),
        "sample_rate": sample_rate,
        "frequency": frequency,
        "period_frames": period_frames,
        "minimum_rms": minimum_rms,
        "minimum_rms_source": rms_source,
        "valid": all(row["valid"] for row in presets),
        "presets": presets,
        "notes": [
            "Original evidence and verdicts are unchanged; this audits quantised saved audio.",
            "Quiet fractions use minimum_rms; sustained-silence errors use the live reference validator.",
            "An invalid reference prevents reliable reclassification of the original transition timings.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--minimum-rms", type=float, help="Override the saved/default signal floor.")
    parser.add_argument("--json-output", type=Path, help="Write a new JSON report; existing files are refused.")
    args = parser.parse_args(argv)
    try:
        report = audit_saved_run(args.run_directory, args.minimum_rms)
        if args.json_output:
            with args.json_output.open("x", encoding="utf-8") as output:
                json.dump(report, output, indent=2, allow_nan=False)
                output.write("\n")
    except (OSError, ValueError, KeyError, wave.Error) as exc:
        parser.exit(2, f"Calibration audit failed: {exc}\n")
    print(f"Calibration audit: {'PASS' if report['valid'] else 'INVALID'}")
    print(f"Signal floor: {report['minimum_rms']:.6f} ({report['minimum_rms_source']})")
    for preset in report["presets"]:
        print(f"Song {preset['song_index']} S{preset['slot']} {preset['name']}: "
              f"{'PASS' if preset['valid'] else 'INVALID'}")
        for history in preset["histories"]:
            channels = "; ".join(
                f"{channel['output']} RMS {channel['rms']:.6f}, "
                f"median {channel['period_rms_median']:.6f}, "
                f"below floor {100 * channel['quiet_fraction_below_minimum_rms']:.1f}%"
                for channel in history["channels"]
            )
            print(f"  History {history['history']}: {channels}")
            for error in history["errors"]:
                print(f"    {error}")
        if not preset["valid"] and not any(history["errors"] for history in preset["histories"]):
            print(f"  {preset['error']}")
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
