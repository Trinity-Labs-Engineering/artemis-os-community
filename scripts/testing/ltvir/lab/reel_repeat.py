# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare Retro Reel with itself and a fixed Set 3 bank at matched or free phase.

Only the separate 251-sample pilot tiles determine the common phase offset.
The three 20-second blocks share that offset. Input gain and polarity come
from the bypass timing bursts. No test passage is used for alignment.
"""

import argparse
import json
from itertools import combinations, product
from pathlib import Path

import numpy as np
from modulation_quality import calibration
from scipy.fft import irfft, rfft
from vir.characterise import finite_db
from vir.measured import harmonics
from vir.metrics import stft_distance
from vir.studio_worker import predict, read

FS = 48000
PERIOD = 20
TILE = 251


def pilot_offset(x, y, cfg, analysis):
    """Estimate lag modulo one pilot tile, then project onto the bank's oscillators."""
    j = cfg["sections"]["Pilot"]
    ref = x[j : j + TILE]
    dt = np.arange(20, 1595) * TILE
    delays = []
    for i in range(3):
        out = y[j + dt[:, None] + i * PERIOD * FS + np.arange(TILE)]
        cc = irfft(rfft(out, axis=1) * np.conj(rfft(ref)), n=TILE, axis=1)
        # The click measurements locate the physical response near sample 300.
        peak = np.argmax(abs(cc[:, 5:100]), axis=1) + 5
        k = np.arange(len(peak))
        left, mid, right = [cc[k, peak + n] for n in (-1, 0, 1)]
        delays.append(peak + (left - right) / (2 * (left + right - 2 * mid)) + TILE)

    t = (j + dt + TILE / 2) / FS
    f = np.array(analysis["components_hz"])
    coef = np.array(analysis["coefficients"])
    target = np.mean(delays, axis=0) - coef[0]
    delta = np.arange(0, PERIOD, 0.001)
    angles = harmonics(delta, f)
    cs, sn = angles[:, 0::2], angles[:, 1::2]
    shifted = np.empty_like(angles)
    shifted[:, 0::2] = cs * coef[1::2] + sn * coef[2::2]
    shifted[:, 1::2] = cs * coef[2::2] - sn * coef[1::2]
    a = harmonics(t, f)
    # Minimise squared error without materialising a pilot for every offset.
    scores = np.sum((shifted @ (a.T @ a)) * shifted, axis=1) - 2 * shifted @ (
        a.T @ target
    )
    return float(delta[scores.argmin()])


def summary(pairs):
    values = [
        [
            finite_db(a, b),
            stft_distance(a, b),
            20 * np.log10(np.linalg.norm(b) / np.linalg.norm(a)),
        ]
        for a, b in pairs
    ]
    return dict(
        zip(["esr_db", "stft_distance", "gain_db"], np.median(values, axis=0).tolist())
    )


def compare(directory, bank, renderer):
    cfg = json.loads((directory / "session.json").read_text())
    if cfg.get("repeats") != 3 or cfg.get("spacing") != PERIOD * FS:
        raise ValueError("Expected the Set 3 three-repeat control")
    info = json.loads((bank / "scores.json").read_text())
    x = read(directory / "take-send.wav")
    y = read(directory / "take-adc.wav")[cfg["delay"] :]
    y -= y[:12000].mean()
    gain = 10 ** (-cfg["return_db"] / 20) / calibration(directory, cfg)
    offset = pilot_offset(x, y / gain, cfg, info["analysis"])
    result = {"pilot_offset_s": offset}
    for key, seconds in [("Record guitar for A/B", 6), ("Test on new noise", 2)]:
        j = cfg["sections"][key]
        dry = x[j : j + seconds * FS]
        actual = []
        for k in j + np.arange(3) * cfg["spacing"]:
            np.testing.assert_array_equal(dry, x[k : k + len(dry)])
            actual.append(y[k : k + len(dry)])
        phase = ((offset + j / FS) / PERIOD) % 1
        matched = predict(renderer, bank, dry, phase) * gain
        free = [predict(renderer, bank, dry, v / 3) * gain for v in range(3)]
        result[key] = {
            "hx_pairs": summary(combinations(actual, 2)),
            "matched": summary(product(actual, [matched])),
            "free": summary(product(actual, free)),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("bank", type=Path)
    parser.add_argument("renderer", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(compare(args.control, args.bank, args.renderer.resolve()), indent=2)
    )
