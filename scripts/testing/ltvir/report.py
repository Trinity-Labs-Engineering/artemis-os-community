"""Regenerate the HX matrix, including missing and failed cells, from the study archive."""

import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

PROFILES = {
    "quick": (256, 512),
    "detail": (1024, 1536),
    "dense": (4096, 1024),
    "denser": (4096, 2048),
    "long": (4096, 4096),
}


def load(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def db(x):
    return 20 * math.log10(max(1e-16, x))


def levels(take):
    """Calculate pre- and post-trim values from stored mono floats, excluding DC in idle."""
    for record in lines(take / "gains.jsonl"):
        if isinstance(record, dict):
            stage, send, trim = record["stage"], record["send_db"], record["return_db"]
        else:
            # Original external observer recorded the complete helper invocation.
            _, stage, args = record
            send, trim = map(float, args[-2:])
        path = take / f"{stage}-adc.wav"
        if not path.exists():
            continue
        with sf.SoundFile(path) as audio:
            peak = ss = count = 0
            for block in audio.blocks(blocksize=65536):
                peak = max(peak, np.max(abs(block)))
                ss += np.sum(block**2)
                count += np.count_nonzero(abs(block) >= 1 - 2**-23)
            audio.seek(12000)
            idle = np.std(audio.read(12000)) if stage in ("pilot", "take") else None
            yield {
                "take": take.name,
                "stage": stage,
                "send_db": send,
                "trim_db": trim,
                "raw_peak_dbfs": db(peak),
                "raw_rms_dbfs": db((ss / len(audio)) ** 0.5),
                "trimmed_peak_dbfs": db(peak) + trim,
                "trimmed_rms_dbfs": db((ss / len(audio)) ** 0.5) + trim,
                "raw_clips": count,
                "raw_idle_dbfs": db(idle) if idle else None,
                "trimmed_idle_dbfs": db(idle) + trim if idle else None,
            }


def matrix(root):
    for i in range(1, 6):
        preset = load(root / "rig" / "presets" / f"hx-{i}" / "preset.json")
        for profile, (n, length) in PROFILES.items():
            take = root / f"hx{i}-{profile}"
            job = load(take / "job.json")
            pair = load(take / "pair.json")
            session = load(take / "session.json")
            workers = lines(take / "worker.jsonl")
            fit = next((w for w in workers if w[0] == "fit"), None)
            for variant in ("off", "on"):
                key = pair.get(variant)
                score = load(take / f"{key}.vir" / "scores.json")
                measurement = score.get("measurement", {})
                row = {
                    "preset": preset["name"],
                    "effect": preset["tags"][0],
                    "midi": preset["midi"]["midi_out"][0],
                    "snapshot": i,
                    "loop": "L1",
                    "virtual": "VL1 B pre",
                    "profile": profile,
                    "smoothing": variant,
                    "max_N": n,
                    "max_L": length,
                    "take_id": job.get("id"),
                    "bank_id": key,
                    "status": "ready" if key else job.get("error", "pending"),
                    "N": score.get("N"),
                    "L": score.get("L"),
                    "hz": session.get("clock", {}).get("hz"),
                    "delay_samples": session.get("delay"),
                    "send_db": session.get("send_db"),
                    "return_db": session.get("return_db"),
                    "pass_db": measurement.get("repeat_db"),
                    "closure_db": measurement.get("closure_db"),
                    "capture_s": fit[1] - job["createdAt"] if fit and variant == "off" else None,
                    "fit_s": fit[2] - fit[1] if fit and variant == "off" else None,
                    "smooth_render_s": score.get("smoothing_render_s"),
                    "worker_peak_mib": max(w[3] for w in workers) / 1024 if workers else None,
                }
                if measurement:
                    row["headroom_db"] = -db(measurement["return_peak"])
                    row["raw_headroom_db"] = row["headroom_db"] + job["returnDb"]
                for label in ("validation", "test", "guitar"):
                    if score:
                        value = score[label + "_db"]
                        row[label + "_db"] = value
                        row[label + "_esr"] = 10 ** (value / 10)
                        row[label + "_on_minus_off_db"] = (
                            pair["smoothed"][label + "_db"] - pair["stock"][label + "_db"]
                        )
                row.update(load(root / "bus" / f"{key}.json"))
                row["listening"] = "No human listening assessment"
                yield row


def write(path, rows):
    rows = list(rows)
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) if row.get(k) is not None else "NA" for k in fields})


if __name__ == "__main__":
    root = Path(sys.argv[1])
    write(root / "baseline.csv", matrix(root))
    write(
        root / "levels.csv",
        (
            r
            for take in sorted(root.glob("hx*-*"))
            if (take / "verified").exists() and take.name[4:] in PROFILES
            for r in levels(take)
        ),
    )
