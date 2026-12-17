"""Run the Houston refinement on a copy of each archived stock bank."""

import argparse
import csv
import json
import shutil
import sys
import tempfile
from pathlib import Path

import soundfile as sf
from vir.characterise import finite_db

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src/houston/bin/capture"))
from modulation_quality import refine


def evaluate(take, renderer):
    job = json.loads((take / "job.json").read_text())
    bank = take / (job["id"] + ".vir")
    scores = json.loads((bank / "scores.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("take-send.wav", "take-return.wav", "loop-send.wav", "loop-return.wav"):
            (work / name).symlink_to((take / name).resolve())
        shutil.copytree(
            bank,
            work / "candidate.vir",
            ignore=shutil.ignore_patterns("capture.json", "scores.json", "model.wav", "original.wav"),
        )
        shutil.copyfile(bank / "scores.json", work / "scores.json")
        refine(work, renderer)
        result = json.loads((work / "scores.json").read_text())
        details = result["artemis"]
        cfg = scores["session"]
        row = {
            "take": take.name,
            "id": job["id"],
            "method": details["method"],
            "scale": details["playback_scale"],
            "send_db": cfg["send_db"],
            "return_db": cfg["return_db"],
            "seed": cfg.get("held_out_seed", cfg["seed"] + 2),
        }
        for key in ("validation_db", "test_db", "guitar_db"):
            row["stock_" + key] = scores[key]
            row[key] = result[key]
            row["change_" + key] = result[key] - scores[key]
        if "held_out_material" in cfg:
            reference = sf.read(bank / "original.wav")[0]
            for label, section in [("bass", slice(0, 192000)), ("di", slice(192000, None))]:
                for prefix, folder in [("stock_", bank), ("", work)]:
                    model = sf.read(folder / "model.wav")[0]
                    row[prefix + label + "_db"] = finite_db(reference[section], model[section])
                row["change_" + label + "_db"] = row[label + "_db"] - row["stock_" + label + "_db"]
        return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renderer", type=Path)
    parser.add_argument("take", type=Path, nargs="+")
    args = parser.parse_args()
    rows = [evaluate(take, args.renderer.resolve()) for take in args.take]
    fields = list(dict.fromkeys(k for row in rows for k in row))
    writer = csv.DictWriter(sys.stdout, fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
