"""Reproduce the experimental Set 2 Dynamix fit from the archived Lower Send take.

This experiment assumes the measured 87-frame dry path and echo search window
of that particular flanger. Never use it as a general-purpose capture worker.
"""

import contextlib
import io
import json
import shutil
import sys
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from modulation_quality import calibration
from scipy.ndimage import gaussian_filter1d, map_coordinates
from scipy.optimize import minimize_scalar
from scipy.signal import lfilter
from vir.bank import Bank, write_vir
from vir.characterise import finite_db
from vir.studio_worker import predict, store

fs = 48000


def clicks(p):
    c = json.loads((p / "session.json").read_text())
    y = sf.read(p / "take-return.wav")[0][c["delay"] :]
    n, L = c["N"], c["L"]
    K = np.array(c["onsets"][:-1])
    arr = (y[K[:, None] + np.arange(L)] - y[12000:24000].mean()).reshape(
        2, n, L
    ) / np.array([0.125, 0.25])[:, None, None]
    return c, arr


def metrics(p):
    c, arr = clicks(p)
    _n, L = c["N"], c["L"]
    fs = 48000
    hz = c["clock"]["hz"]
    times = np.asarray(c["onsets"][:-1]) - 24000
    a = arr.reshape(-1, L)
    pk = np.argmax(abs(a[:, 235:640]), axis=1) + 235
    win = np.arange(-3, 6)
    sq = a[np.arange(len(a))[:, None], pk[:, None] + win] ** 2
    delay = pk + sq @ win / np.sum(sq, axis=1) - 87
    print("initial quantiles", np.percentile(delay, [0, 1, 5, 25, 50, 75, 95, 99, 100]))
    phase = (times + 87 + delay) / fs

    def design(t, h, N=13):
        ang = t[:, None] * 2 * np.pi * h * np.arange(1, N + 1)
        return np.c_[np.ones(len(t)), np.cos(ang), np.sin(ang)]

    keep = np.ones(len(pk), bool)

    def fit(h, N=13):
        B = design(phase, h, N)
        co = np.linalg.lstsq(B[keep], delay[keep], rcond=None)[0]
        return co, B @ co - delay

    for step in (12, 7, 4, 2):
        opt = minimize_scalar(
            lambda h, mask=keep: np.mean(fit(h)[1][mask] ** 2),
            bounds=(hz - 0.0015, hz + 0.0015),
            method="bounded",
            options={"xatol": 1e-10},
        )
        hz = opt.x
        co, res = fit(hz)
        keep = abs(res) < step
        print(
            "hz",
            hz,
            "residual samples",
            np.round(np.percentile(abs(res), [25, 50, 75, 90, 95, 99, 100]), 3),
            "kept",
            sum(keep),
        )
    print(
        "residual per time chunk",
        np.round(res.clip(-1, 1).reshape(16, -1).mean(axis=1), 3),
    )
    print("harmonic amplitude", np.round(np.hypot(*np.split(co[1:], 2)), 2))
    return c, arr, co, hz, keep, delay


def fractional(x, shift):
    return np.fft.irfft(
        np.fft.rfft(x, axis=-1)
        * np.exp(-2j * np.pi * np.fft.rfftfreq(x.shape[-1]) * shift[:, None]),
        axis=-1,
    )


def delays(co, hz, t0, count):
    def D(t):
        a = 2 * np.pi * t[:, None] * hz / fs * np.arange(1, (len(co) + 1) // 2)
        return co[0] + np.c_[np.cos(a), np.sin(a)] @ co[1:]

    total = np.zeros(len(t0))
    output = []
    for j in range(count):
        output.append(87 + total)
        total = total + D(t0 - total)
    return output


def get_data(p):
    with contextlib.redirect_stdout(io.StringIO()):
        c, _arr, co, hz, _, _ = metrics(p)
    x = sf.read(p / "take-send.wav")[0]
    y = sf.read(p / "take-return.wav")[0][c["delay"] :]
    y -= y[12000:24000].mean()
    return c, co, hz, x, y


def train(c, co, hz, x, y, count=14, span=672):
    start = c["sections"]["Select N and L"]
    t = np.arange(fs) + start - 24000
    lag = delays(co, hz, t, count)
    k = np.arange(-24, span - 24)
    low = []
    for sigma, offs in [
        (0, range(-16, 40)),
        (4, range(40, 161, 7)),
        (15, range(160, 600, 26)),
    ]:
        g = np.zeros((len(offs), len(k)))
        g[np.arange(len(offs)), np.array(list(offs)) + 24] = 1
        if sigma:
            g = gaussian_filter1d(g, sigma, axis=1, mode="constant")
        g /= np.sqrt((g * g).sum(axis=1, keepdims=True))
        low.append((sigma, np.asarray(list(offs)), g))
    basis = np.concatenate([g for _, _, g in low])
    v = x[start : start + fs]
    A = np.empty((fs, len(basis) * count), dtype="float64")
    col = 0
    for l in lag:
        for sigma, offs, g in low:
            u = gaussian_filter1d(v, sigma, mode="constant") if sigma else v
            if sigma:
                imp = np.zeros(2 * sigma * 5 + 1)
                imp[sigma * 5] = 1
                u = u / np.linalg.norm(gaussian_filter1d(imp, sigma))
            at = np.arange(fs)[:, None] - l[:, None] - offs
            A[:, col : col + len(offs)] = map_coordinates(
                u, [at], order=3 if not sigma else 1, mode="constant"
            )
            col += len(offs)
    target = y[start : start + fs]
    for filt in ["flat", "pink", "brown"]:
        if filt == "flat":
            B = A
            ref = target
        else:
            # Shelving weights to reduce broad-band bias during fitting.
            pole = 0.985 if filt == "pink" else 0.995
            zero = 0.85 if filt == "pink" else 0.45
            B = lfilter([1, -zero], [1, -pole], A, axis=0)
            ref = lfilter([1, -zero], [1, -pole], target)
        ac = B.T @ B
        rhs = B.T @ ref
        for alpha in [0.008]:
            weights = np.linalg.solve(
                ac + np.eye(len(ac)) * (A[:1000] ** 2).mean() * len(A) * alpha, rhs
            )
            yield filt, weights.reshape(count, -1) @ basis, k


def generate(co, hz, templates, k, N=4096, L=6144):
    out = np.zeros((N, L + 1))
    for delay, template in zip(
        delays(co, hz, np.arange(N) / N * fs / hz, len(templates)), templates
    ):
        at = np.rint(delay).astype(int)
        for start in range(0, N, 512):
            sel = slice(start, start + 512)
            z = fractional(template[None, :], delay[sel] - at[sel])
            ind = at[sel, None] + k[None, :]
            out[sel][np.arange(len(ind))[:, None], np.minimum(ind, L)] += z
    return Bank(out[:, None, :-1].copy(), fs, float(fs / hz))


def export(source, dest, renderer):
    start = time.time()
    c, co, hz, x, y = get_data(source)
    hz = float(hz)
    job = json.loads((source / "job.json").read_text())
    key = uuid.uuid5(uuid.UUID(job["id"]), "experiment-comb-v1").hex
    # Smallest phase grid within 0.05 dB of the full validation result.
    _, h, k = next(train(c, co, hz, x, y, count=18))
    b = generate(co, hz, h, k, N=2048, L=8192)
    scale = calibration(source, c)
    b.ir *= scale
    m = {
        "dc": float(
            sf.read(source / "take-return.wav", start=c["delay"] + 12000, frames=12000)[
                0
            ].mean()
        ),
        "return_peak": float(np.max(abs(y))),
    }
    b.source.update(
        session=c,
        measurement=m,
        phase_origin_samples=24000,
        source_take=job["id"],
        artemis={"method": "experimental echo fit", "playback_scale": scale},
        delay_coefficients=co.tolist(),
        delay_clock_hz=hz,
    )
    dest.mkdir()
    path = dest / (key + ".vir")
    write_vir(path, b)
    sc = {
        "session": c,
        "measurement": m,
        "source_take": job["id"],
        "phase_origin_samples": 24000,
        "artemis": b.source["artemis"],
        "N": b.bins,
        "L": b.ir.shape[-1],
        "delay_clock_hz": hz,
    }
    for section, n, score in [
        ("Select N and L", 2, "validation_db"),
        ("Test on new noise", 2, "test_db"),
        ("Record guitar for A/B", 6, "guitar_db"),
    ]:
        j = c["sections"][section]
        xx = x[j : j + n * fs]
        ref = y[j : j + n * fs]
        z = predict(renderer, path, xx, ((j - 24000) / b.period_samples) % 1)
        sc[score] = finite_db(ref * scale, z)
        if score == "validation_db":
            sc["validation_second_db"] = finite_db(ref[fs:] * scale, z[fs:])
        if score == "guitar_db":
            for name, v in [("original", ref), ("model", z / scale)]:
                sf.write(path / (name + ".wav"), v, fs, subtype="FLOAT")
    sc["artemis"]["elapsed_s"] = time.time() - start
    label = {
        "kind": "ltvir",
        "profile": job["profile"],
        "id": key,
        "name": "Set 2 · Dynamix · Lab",
        "status": "ready",
        "loops": [1],
        "createdAt": int(start),
        "sendDb": c["send_db"],
        "returnDb": c["return_db"],
        "hz": hz,
        "delay": c["delay"],
        "guitarDb": sc["guitar_db"],
        "noiseDb": sc["test_db"],
        "source_take": job["id"],
    }
    store(path / "scores.json", sc)
    store(path / "capture.json", label)
    store(dest / "job.json", label)
    store(dest / "scores.json", sc)
    for name in ["session.json", "take-send.wav", "take-return.wav", "recall.json"]:
        shutil.copyfile(source / name, dest / name)
    print(source, label, sc["validation_second_db"], flush=True)


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]).resolve())
