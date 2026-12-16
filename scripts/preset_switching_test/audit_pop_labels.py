"""Compare a directly timestamped quiet-input capture with a labelled pop table.

This is an audit of the existing detector, not a classifier trained on the labels.
Columns in the Markdown table are source slots; rows are destinations.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from audit_calibration import _read_audio
from measurement import analyse_pop


def read_labels(text: str) -> dict[tuple[int, int], bool]:
    labels = {}
    slots = None
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(cells) != 6:
            continue
        if not cells[0] and all(value.isdigit() for value in cells[1:]):
            if slots is not None or len(set(cells[1:])) != 5:
                raise ValueError("Expected one table with five unique preset labels")
            # Headers are preset names/numbers, not necessarily Jam slots.
            # For example Analog 6/7 occupy slots 1/2 in Analog Popping.
            slots = {value: index for index, value in enumerate(cells[1:], 1)}
            continue
        if slots is None or cells[0] not in slots:
            continue
        target = slots[cells[0]]
        for source, value in enumerate(cells[1:], 1):
            if source == target:
                continue
            if value not in {"0", "1", "2"} or (source, target) in labels:
                raise ValueError("Invalid or duplicate directed-pair label")
            labels[source, target] = value != "0"
    if len(labels) != 20:
        raise ValueError("Expected all 20 directed pairs, with columns as sources")
    return labels


def verdict(rows: list[dict], labels: dict, capture_faults: list) -> dict:
    observed = {(row["source"], row["target"]) for row in rows}
    invalid = sum(not row["pop_analysis_valid"] for row in rows)
    valid_rows = [row for row in rows if row["pop_analysis_valid"]]
    counts = {
        "true_positive": sum(row["expected"] and row["pop_detected"] for row in valid_rows),
        "false_negative": sum(row["expected"] and not row["pop_detected"] for row in valid_rows),
        "false_positive": sum(not row["expected"] and row["pop_detected"] for row in valid_rows),
        "true_negative": sum(not row["expected"] and not row["pop_detected"] for row in valid_rows),
        "unmeasurable": invalid,
    }
    missing = sorted(set(labels) - observed)
    return {
        **counts,
        "samples": len(rows),
        "directed_pairs": len(observed),
        "missing_pairs": missing,
        "capture_faults": capture_faults,
        "exact_match": bool(rows) and not missing and not capture_faults and not invalid
        and not counts["false_positive"] and not counts["false_negative"],
    }


def audit(run: Path, *, quiet_input: bool = False, held_note: bool = False) -> dict:
    metadata = json.loads((run / "capture.json").read_text())
    label_bytes = (run / "expected_pops.md").read_bytes()
    labels = read_labels(label_bytes.decode())
    table_labels = dict(labels)
    listener_path = run / "listener_labels.json"
    listener_bytes = listener_path.read_bytes() if listener_path.is_file() else None
    overrides = {}
    if listener_bytes is not None:
        for event in json.loads(listener_bytes)["events"]:
            pair = (event["source"], event["target"])
            if pair not in labels or pair in overrides or type(event["pop"]) is not bool:
                raise ValueError("Invalid or duplicate recording-specific listener label")
            overrides[pair] = event["pop"]
        labels.update(overrides)
    rate = metadata["sample_rate"]
    float_audio = run / "wet_float32.npy"
    if float_audio.is_file():
        audio = np.load(float_audio, allow_pickle=False).astype(np.float64)
        audio_path = float_audio
    else:
        audio_path = run / "wet.wav"
        audio, actual_rate = _read_audio(audio_path)
        if rate != actual_rate:
            raise ValueError("Capture and WAV sample rates differ")
    if audio.ndim != 2 or audio.shape[1] != 2:
        raise ValueError("Expected both physical output channels")

    def reference(start: int, end: int) -> SimpleNamespace:
        if not 0 <= start < end <= len(audio):
            raise ValueError("Missing steady reference audio")
        samples = audio[start:end]
        # Pop analysis uses these statistics only; quiet input cannot provide
        # the periodic stimulus template required by the latency analyser.
        return SimpleNamespace(
            rms=np.sqrt(np.mean(samples ** 2, axis=0)),
            peak=np.max(np.abs(samples), axis=0),
            slew_peak=np.max(np.abs(np.diff(samples, axis=0)), axis=0),
        )

    events = metadata["events"]
    rows = []
    for index, event in enumerate(events):
        source, target, frame = event["source"], event["target"], event["frame"]
        if (source, target) not in labels:
            raise ValueError("Unexpected pair in recording")
        if index and frame - events[index - 1]["frame"] < round(rate * 2.8):
            raise ValueError("Commands too close for uncontaminated references")
        before = reference(frame - rate, frame - round(rate * .2))
        after = reference(frame + rate * 2, frame + round(rate * 2.8))
        measurement = analyse_pop(audio, frame, frame + round(rate * 1.5), before, after, rate, quiet_input=quiet_input, held_note=held_note)
        rows.append({
            "source": source, "target": target, "event_frame": frame,
            "expected": labels[source, target], "table_expected": table_labels[source, target],
            "label_basis": "recording-specific listener" if (source, target) in overrides else "POPS.md",
            **measurement,
        })
    return {
        "run": str(run.resolve()),
        "quiet_input_asserted": quiet_input, "held_note_asserted": held_note,
        "event_time_basis": metadata["event_time_basis"],
        "table_orientation": "column=source, row=destination",
        "labels_sha256": hashlib.sha256(label_bytes).hexdigest(),
        "listener_labels_sha256": hashlib.sha256(listener_bytes).hexdigest() if listener_bytes else None,
        "audio_sha256": hashlib.sha256(audio_path.read_bytes()).hexdigest(),
        "detector_sha256": hashlib.sha256(Path(__file__).with_name("measurement.py").read_bytes()).hexdigest(),
        "summary": verdict(rows, labels, metadata["statuses"]),
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path, help="New JSON path; existing files are refused")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--held-note", action="store_true", help="Assert an already ringing note, no replucking near switches")
    mode.add_argument("--quiet-input", action="store_true",
                        help="Assert no played/generated input; enable the quiet startup screen")
    args = parser.parse_args()
    result = audit(args.run, quiet_input=args.quiet_input, held_note=args.held_note)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(result["summary"], indent=2))
    return 0 if result["summary"]["exact_match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
