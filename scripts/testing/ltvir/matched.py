"""Verify five on-device Detail banks and refit the same recordings with stock LTVIR."""

import argparse
import csv
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from bus_score import score
from pair import passages
from vir import studio_worker
from vir.bank import read_vir
from vir.characterise import finite_db


def load(path):
    return json.loads(path.read_text())


def verify(take, renderer):
    job = load(take / "job.json")
    path = take / (job["id"] + ".vir")
    bank = read_vir(path)
    scores = load(path / "scores.json")
    details = scores["artemis"]
    scale = details["playback_scale"]
    if bank.source["artemis"]["playback_scale"] != scale:
        raise ValueError(f"{take} has inconsistent playback gain")
    for key, x, y, elapsed in passages(take, scores):
        prediction = studio_worker.predict(
            renderer, path, x, (elapsed / bank.period_samples) % 1
        )
        np.testing.assert_allclose(
            finite_db(y * scale, prediction), scores[key], atol=0.001
        )
        if key == "guitar_db":
            for name, expected in [("original", y), ("model", prediction / scale)]:
                audio, fs = sf.read(path / (name + ".wav"))
                if fs != 48000:
                    raise ValueError(f"Unexpected sample rate in {path / name}")
                np.testing.assert_allclose(audio, expected, atol=2e-6)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("session.json", "take-send.wav", "take-return.wav"):
            (work / name).symlink_to((take / name).resolve())
        # Fit reads the guitar from take-send.wav. Other stages require the DI file.
        studio_worker.run("fit", work, work / "unused.wav", renderer)
        stock = load(work / "scores.json")
    np.testing.assert_allclose(
        stock["validation_db"],
        details["validation_halves_and_full_db"]["stock"][2],
        atol=0.001,
    )
    row = {
        "name": job["name"],
        "id": job["id"],
        "hz": job["hz"],
        "delay": job["delay"],
        "send": job["sendDb"],
        "trim": job["returnDb"],
        "method": details["method"],
        "scale": scale,
        "N": scores["N"],
        "L": scores["L"],
        "stock_test_db": stock["test_db"],
        "test_db": scores["test_db"],
        "stock_guitar_db": stock["guitar_db"],
        "guitar_db": scores["guitar_db"],
        "extra_s": details["elapsed_s"],
    }
    fit = json.loads((take / "worker.jsonl").read_text().splitlines()[-1])
    if fit[0] != "fit":
        raise ValueError(f"No fit timing for {take}")
    row.update(
        capture_s=fit[1] - job["createdAt"],
        fit_s=fit[2] - fit[1],
        peak_mib=fit[3] / 1024,
    )
    return row


def compare(root, renderer, slot):
    row = verify(root / f"hx{slot}-final", renderer)
    old = load(root / f"hx{slot}-detail" / "pair.json")["off"]
    for key, prefix in [(old, "baseline_"), (row["id"], "matched_")]:
        bus = score(root / "bus" / (key + ".wav"))
        for field in [
            "bus_raw_db",
            "bus_B_vs_A_db",
            "P_idle_dbfs",
            "bus_floor_corrected_db",
        ]:
            row[prefix + field] = bus.get(field, "NA")
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renderer", type=Path)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    rows = [compare(args.root, args.renderer.resolve(), slot) for slot in range(1, 6)]
    writer = csv.DictWriter(sys.stdout, rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
