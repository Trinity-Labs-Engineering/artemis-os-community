#!/usr/bin/env python3
"""Replay all retained transition WAVs into a new report without changing a run."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
import wave

import numpy as np

from audit_calibration import _read_audio
from measurement import Preset, analyse_pop, analyse_transition, grouped_summary
from saved_references import reconstruct
from run_test import annotate_pop_failure, annotate_transition_qualification, evaluate_release_targets


def reanalyse_saved_run(run: Path) -> dict[str, Any]:
    run = run.resolve()
    original = json.loads((run / "results.json").read_text(encoding="utf-8"))
    manifest = json.loads((run / "test_manifest.json").read_text(encoding="utf-8"))
    stream_faults = list(manifest.get("portaudio_status", []))
    captures = {row["transitionIndex"]: row for row in original.get("transition_captures", [])}
    if not original.get("results") or any(
        row["transition_index"] not in captures for row in original["results"]
    ):
        raise ValueError("Replay requires every transition WAV; run with --save-all-transitions.")

    def read_audio(filename: str) -> np.ndarray:
        path = (run / filename).resolve()
        if not path.is_relative_to(run):
            raise ValueError("Audio evidence must be inside the saved run directory.")
        audio, sample_rate = _read_audio(path)
        if sample_rate != manifest["sample_rate"]:
            raise ValueError(f"Unexpected sample rate in {filename}.")
        return audio

    calibration = read_audio(original["calibration_evidence"].get("file", "calibration.wav"))
    period = round(manifest["sample_rate"] / manifest["square_wave_frequency"])
    kinds = {}
    for row in original["results"]:
        for direction in ("source", "target"):
            kinds[(row[f"{direction}_song_index"], row[f"{direction}_slot"])] = (
                "virtual" if row.get(f"{direction}_type") == "Virtuals" else "analog"
            )
    presets = {}
    for segment in original["calibration_evidence"]["segments"]:
        key = (segment["songIndex"], segment["slot"])
        presets[key] = Preset(key[1], segment["name"], kinds.get(key, "virtual"))
    references = reconstruct(calibration, original["calibration_evidence"], presets, period,
                             manifest.get("minimum_rms", 0.01))

    positioning = {
        (check["repetition"], check["songIndex"]): check["correct_switch"]
        for check in original["positioning_checks"]
    }
    rows, last_sequence, source_valid = [], None, False
    for previous in original["results"]:
        capture = captures[previous["transition_index"]]
        sequence = (previous["repetition"], previous["source_song_index"])
        if sequence != last_sequence:
            source_valid = positioning[sequence]
            last_sequence = sequence
        audio = read_audio(capture["file"])
        measured = analyse_transition(
            audio, capture["eventFrame"], capture["analysisEndFrame"],
            references[(capture["sourceSongIndex"], capture["sourceSlot"])],
            references[(capture["targetSongIndex"], capture["targetSlot"])],
            manifest["sample_rate"], period,
            settle_hold_ms=manifest["settle_hold_ms"], smoothing_ms=manifest["smoothing_ms"],
            target_ms=previous["target_ms"], phase_origin_frame=capture["phaseOriginFrame"],
        )
        measured.update(analyse_pop(
            audio, capture["eventFrame"], capture["analysisEndFrame"],
            references[(capture["sourceSongIndex"], capture["sourceSlot"])],
            references[(capture["targetSongIndex"], capture["targetSlot"])],
            manifest["sample_rate"],
        ))
        row = {**previous}
        for obsolete in ("failure", "invalid_reason", "restored_source_confidence"):
            row.pop(obsolete, None)
        row.update(measured)
        annotate_transition_qualification(row, source_valid)
        if previous.get("navigation_error"):
            row.update(
                qualified=False, failure_class="navigation-failure",
                invalid_reason=previous["navigation_error"],
            )
        if stream_faults:
            # A missing/corrupted capture period can resemble an audible
            # switch. The original runner invalidates the entire timed run;
            # replay must not turn those samples into hardware latency claims.
            row.update(
                qualified=False, speed_pass=False, failure_class="capture-stream-fault",
                invalid_reason="PortAudio reported stream faults; timing is invalid: " + "; ".join(stream_faults),
            )
        annotate_pop_failure(row)
        row["saved_capture"] = capture["file"]
        row["original_verdict"] = {
            field: previous.get(field)
            for field in ("correct_switch", "measurable", "settled_ms", "qualified", "failure_class", "pop_detected")
        }
        source_valid = measured["correct_switch"] and not previous.get("navigation_error")
        rows.append(row)

    summary = grouped_summary(rows)
    return {
        "source_run": str(run),
        "method": "Replay of all saved 16-bit PCM captures with current measurement.py; original files unchanged.",
        "original_execution_status": original.get("execution_status"),
        "original_failure": original.get("failure"),
        "capture_stream_faults": stream_faults,
        "limits": [
            "Calibration is rebuilt from quantised saved audio; invalid calibration aborts replay.",
            "Original positioning verdicts are reused: they already required level and spectral checks; positioning WAVs were not retained.",
            "Follow-on qualification is recomputed; original navigation failures remain invalid.",
            "This reanalyses audio only; original runtime, transport and interruption failures are not cleared.",
        ],
        "sample_count": len(rows),
        "counts": {
            "pops": sum(row["pop_detected"] for row in rows),
            "correct": sum(row["correct_switch"] for row in rows),
            "qualified": sum(row["qualified"] for row in rows),
            "complete_timing": sum(row["measurable"] for row in rows),
            "speed_pass": sum(row["speed_pass"] for row in rows),
        },
        "summary": summary,
        "summary_by_scope": {
            scope: grouped_summary([row for row in rows if row["transition_scope"] == scope])
            for scope in ("preset", "song")
        },
        "release_evaluation": evaluate_release_targets(rows, summary),
        "results": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("output_json", type=Path, help="New report path; existing files are refused.")
    args = parser.parse_args(argv)
    try:
        report = reanalyse_saved_run(args.run_directory)
        with args.output_json.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write("\n")
    except (OSError, ValueError, KeyError, wave.Error) as exc:
        parser.exit(2, f"Replay failed: {exc}\n")
    print(args.output_json)
    print(json.dumps(report["counts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
