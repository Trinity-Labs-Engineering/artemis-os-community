"""Make a separately playable, phase-smoothed copy of a Houston diagnostic take."""

import argparse
import json
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from vir.bank import read_vir, write_vir
from vir.characterise import finite_db
from vir.studio_worker import predict, store


def smooth(bank):
    """Filter the phase axis once, independently for every route, speed and tap."""
    if bank.mixing is not None:
        raise ValueError("Basis bank requires independent validation of curve smoothing")
    grid = bank.ir.reshape(-1, bank.bins, *bank.ir.shape[1:])
    grid[:] = (np.roll(grid, 1, axis=1) + 2 * grid + np.roll(grid, -1, axis=1)) / 4


def passages(take, scores):
    session = scores["session"]
    delay = session["delay"]
    with sf.SoundFile(take / "take-send.wav") as dry, sf.SoundFile(take / "take-return.wav") as wet:
        for audio in (dry, wet):
            if audio.samplerate != 48000 or audio.channels != 1 or len(audio) != session["frames"]:
                raise ValueError("Expected a complete mono 48 kHz take")
        for key, section, seconds in [
            ("validation_db", "Select N and L", 2),
            ("test_db", "Test on new noise", 2),
            ("guitar_db", "Record guitar for A/B", 6),
        ]:
            start = session["sections"][section]
            dry.seek(start)
            wet.seek(start + delay)
            x = dry.read(seconds * 48000)
            y = wet.read(len(x)) - scores["measurement"]["dc"]
            yield key, x, y, start - scores["phase_origin_samples"]


def replay(renderer, path, take, scores):
    bank = read_vir(path)
    values = {}
    for key, x, y, elapsed in passages(take, scores):
        got = predict(renderer, path, x, (elapsed / bank.period_samples) % 1)
        values[key] = finite_db(y, got)
    return values, y, got


def pair(take, renderer):
    job = json.loads((take / "job.json").read_text())
    source = take / (job["id"] + ".vir")
    scores = json.loads((source / "scores.json").read_text())
    if scores["session"] != json.loads((take / "session.json").read_text()):
        raise ValueError("Bank and take sessions differ")
    old, original, model = replay(renderer, source, take, scores)
    for key, value in old.items():
        if abs(value - scores[key]) > 0.001:
            raise ValueError(f"Stock replay mismatch {key}: {value} vs {scores[key]}")
    for name, expected in (("model", model), ("original", original)):
        saved, fs = sf.read(source / (name + ".wav"))
        if fs != 48000 or np.max(np.abs(saved - expected)) > 1e-6:
            raise ValueError(f"Stock {name} mismatch")
    start = time.monotonic()
    bank = read_vir(source)
    smooth(bank)
    provenance = {"source_take": job["id"], "smoothing": "circular [1, 2, 1] / 4, one pass"}
    bank.source.update(provenance)
    key = uuid.uuid5(uuid.UUID(job["id"]), "phase-121-v1").hex
    with tempfile.TemporaryDirectory(dir=take) as tmp:
        target = Path(tmp) / (key + ".vir")
        write_vir(target, bank)
        values, reference, prediction = replay(renderer, target, take, scores)
        sf.write(target / "original.wav", reference, 48000, subtype="FLOAT")
        sf.write(target / "model.wav", prediction, 48000, subtype="FLOAT")
        label = json.loads((source / "capture.json").read_text())
        label.update(
            id=key,
            name=label["name"].removesuffix("Off") + "On",
            noiseDb=values["test_db"],
            guitarDb=values["guitar_db"],
            **provenance,
        )
        store(target / "capture.json", label)
        scores.update(values, **provenance, smoothing_render_s=time.monotonic() - start)
        scores["source_trials"] = scores.pop("trials")
        scores["source_rate_prediction"] = scores.pop("rate_prediction")
        store(target / "scores.json", scores)
        target.rename(take / target.name)
    return {"off": job["id"], "on": key, "stock": old, "smoothed": values}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renderer", type=Path)
    parser.add_argument("take", type=Path)
    args = parser.parse_args()
    print(json.dumps(pair(args.take, args.renderer.resolve())))
