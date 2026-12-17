"""Measure both RCA channels from an archived US-1x2 solo and inversion run."""

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf


def db(power):
    return 10 * np.log10(np.maximum(power, 1e-16))


def score(path):
    log = path.with_suffix(".log").read_text().splitlines()
    start = float(log[0])
    x, fs = sf.read(path)
    if fs != 48000 or x.ndim != 2 or x.shape[1] != 2:
        raise ValueError("Expected stereo at 48 kHz")
    if "overrun" in path.with_suffix(".alsa").read_text().lower():
        raise ValueError("ALSA overrun")
    if not any(line.startswith('["restore"') for line in log):
        raise ValueError("Missing route restoration")
    levels, result = {}, {}
    for line in log:
        if not line.startswith("START "):
            continue
        _, mode, timestamp = line.split()
        if mode not in ("A", "B", "P") or mode in levels:
            raise ValueError("Unexpected bus sequence")
        # The JACK player has a 120 ms lead. Leave 100 ms on either side.
        s = round((float(timestamp) - start + 0.12) * fs)
        y = x[s - 4800 : s + 292800]
        idle = x[s - 24000 : s - 9600]
        if (
            s < 24000
            or len(y) != 297600
            or len(idle) != 14400
            or np.max(abs(y)) >= 0.998
        ):
            raise ValueError(f"Missing or clipped passage on {mode}")
        signal = np.mean(y**2, axis=0)
        floor = np.mean(idle**2, axis=0)
        if mode != "P" and np.min(db(signal) - db(floor)) <= 12:
            raise ValueError(f"Solo {mode} is too quiet")
        levels[mode] = signal, floor
        result[mode + "_rms_dbfs"] = db(signal.mean())
        result[mode + "_idle_dbfs"] = db(floor.mean())
        result[mode + "_peak_dbfs"] = db(np.max(abs(y)) ** 2)
    if list(levels) != ["A", "B", "P"]:
        raise ValueError("Expected A solo, B solo and the inverted sum")
    a, na = levels["A"]
    b, _ = levels["B"]
    p, np_idle = levels["P"]
    result.update(
        bus_raw_db=db(p.mean() / a.mean()),
        bus_B_vs_A_db=db(b.mean() / a.mean()),
        bus_raw_l_db=db(p[0] / a[0]),
        bus_raw_r_db=db(p[1] / a[1]),
    )
    # Near the floor, subtraction is too sensitive to fluctuations in idle power.
    if np.min(db(p) - db(np_idle)) > 10:
        result["bus_floor_corrected_db"] = db((p - np_idle).mean() / (a - na).mean())
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    print(json.dumps(score(parser.parse_args().recording), indent=2))
