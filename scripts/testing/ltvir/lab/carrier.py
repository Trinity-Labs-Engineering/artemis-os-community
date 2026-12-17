"""One-off HX carrier study. Never used by the production capture path."""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from modulation_quality import calibration
from scipy.optimize import minimize_scalar
from scipy.signal import find_peaks
from vir import studio as s
from vir.bank import Bank, write_vir
from vir.characterise import finite_db
from vir.studio_worker import predict, read, send, store

fs = 48000


def analyse(y, x):
    # A repeated 251-sample tile shows folded carriers. Resolve folds by
    # correlating the demodulated complex tile with the known input.
    stride = s.SHORT
    x = x[s.LEAD : s.LEAD + stride]
    Y = y[s.LEAD : s.LEAD + s.REPEATS * stride].reshape(-1, stride)[24:].copy()
    Y -= Y.mean(axis=0)
    win = np.hanning(len(Y))
    spec = (abs(np.fft.rfft(Y * win[:, None], axis=0)) ** 2).sum(axis=1)
    peaks = find_peaks(spec)[0]

    def frequency(Z, coarse):
        t = -2j * np.pi * np.arange(len(Z)) * stride / fs
        w = np.hanning(len(Z))

        def err(h):
            a = (np.exp(t * h) * w) @ Z[:, ::4]
            return -float(np.vdot(a, a).real)

        return minimize_scalar(
            err,
            bounds=(coarse - 0.065, coarse + 0.065),
            method="bounded",
            options={"xatol": 1e-11},
        ).x

    rows = []
    for k in peaks[np.argsort(-spec[peaks])[:3]]:
        f = frequency(Y, k * fs / stride / len(Y))
        halves = [frequency(part, f) for part in np.split(Y, 2)]
        if abs(halves[0] - halves[1]) > 0.003:
            raise ValueError("Carrier changed between pilot halves")
        z = np.exp(-2j * np.pi * f * np.arange(len(Y)) * stride / fs) @ Y * 2 / len(Y)
        aliased = f + np.arange(-60, 61) * fs / stride
        demod = z * np.exp(-2j * np.pi * aliased[:, None] * np.arange(stride) / fs)
        corr = abs(
            np.fft.ifft(np.fft.fft(demod, axis=-1) * np.conj(np.fft.fft(x)), axis=-1)
        )
        i, j = np.unravel_index(corr.argmax(), corr.shape)
        rho = corr[i, j] / np.linalg.norm(x) / np.linalg.norm(z)
        if rho < 0.35:
            raise ValueError("No unambiguous carrier")
        rows.append(
            {
                "hz": float(abs(aliased[i])),
                "lag": int(j),
                "corr": float(rho),
                "folded_hz": float(f),
                "halves_hz": halves,
            }
        )
    a = rows[0]["hz"]
    hi, lo = sorted([r["hz"] for r in rows[1:]], reverse=True)
    b = (hi + lo) / 2
    if abs(hi - lo - 2 * a) > 0.005:
        raise ValueError("Sidebands are not compatible")
    # Fit a common repeat period to three strong tones. Its fundamental
    # is a container clock and is not the audible ring frequency.
    q = np.arange(1, 1201)
    candidates = q[(a / q < 12) & (abs(np.rint(q * b / a) * a / q - b) < 0.0009)]
    if len(candidates) == 0:
        raise ValueError("Could not find an accurate common period")
    q = int(candidates[0])
    p = round(q * b / a)
    base = (a * q + 0.32 * b * p) / (q * q + 0.32 * p * p)
    return {
        "hz": base,
        "carrier_hz": a,
        "spacing_hz": b,
        "carrier_order": q,
        "spacing_order": p,
        "observations": rows,
    }


def schedule(work, cfg, guitar):
    d = cfg["delay"]
    clock = analyse(read(work / "pilot-return.wav")[d:], read(work / "pilot-send.wav"))
    rng = np.random.default_rng(45429)
    n = 384
    L = 1024
    starts = s.LEAD + np.r_[0, np.cumsum(rng.integers(L + 128, L + 768, 2 * n))]
    first = int(starts[-1]) + L + s.LEAD
    plan = s.Plan(
        n,
        L,
        fs / clock["hz"],
        1,
        starts,
        first,
        first + 2 * fs + s.LEAD,
        first + 5 * fs,
        first + 12 * fs,
    )
    cfg.update(
        clock=clock,
        N=n,
        L=L,
        fs=fs,
        seed=s.SEED,
        R=2,
        period_samples=plan.period,
        sections=plan.sections(),
        frames=plan.frames,
        probe="aperiodic clicks for carrier fit",
        amplitudes=[0.125, 0.25],
        onsets=starts.tolist(),
    )
    store(work / "session.json", cfg)
    send(work, "take", plan.audio(read(guitar)))


def frequencies(clock):
    a, b = clock["carrier_hz"], clock["spacing_hz"]
    q, p = clock["carrier_order"], clock["spacing_order"]
    offsets = np.array([0, 1, -1, 3, -3, 5, -5, 7, -7])
    return a + offsets * b, q + offsets * p


def build(cfg, wet, dc):
    # Each lag is a DC term and signed sinusoids. Regress against the
    # click times, then rotate each coefficient to output phase.
    clock = cfg["clock"]
    length = cfg["L"]
    f, m = frequencies(clock)
    starts = np.array(cfg["onsets"][:-1])
    anchor = cfg["sections"]["Select N and L"]
    B = np.exp(2j * np.pi * (starts[:, None] - anchor) * f / fs)
    A = np.column_stack([np.ones(len(starts)), B.real, B.imag])
    A *= np.repeat(cfg["amplitudes"], cfg["N"])[:, None]
    r = wet[starts[:, None] + cfg["delay"] + np.arange(length)] - dc
    coeff = np.linalg.solve(A.T @ A, A.T @ r)
    c, d = np.split(coeff[1:], 2)
    rot = (c - 1j * d) * np.exp(-2j * np.pi * f[:, None] * np.arange(length) / fs)
    return coeff[0], rot, m, anchor


def fit(work, cfg, exe):
    start = time.monotonic()
    x = read(work / "take-send.wav")
    y = read(work / "take-return.wav")
    s.check_return(y, cfg["frames"])
    delay = cfg["delay"]
    quiet = y[delay + 12000 : delay + 24000]
    dc = float(quiet.mean())
    constant, c, m, anchor = build(cfg, y, dc)
    period = cfg["period_samples"]
    scale = calibration(work, cfg)
    trials = []

    def section(name, duration):
        k = cfg["sections"][name]
        n = duration * fs
        return (
            x[k : k + n],
            y[k + delay : k + delay + n] - dc,
            ((k - anchor) / period) % 1,
        )

    vx, vy, phase = section("Select N and L", 2)
    candidate = work / "candidate.vir"
    best = 0.0
    chosen = None
    for count, N, L in [
        (1, 8192, 256),
        (3, 24576, 256),
        (7, 24576, 256),
        (9, 24576, 512),
    ]:
        (work / "status.txt").write_text(f"Testing {count} signed frequencies")
        # Compensate only the predictable linear interpolation rolloff.
        orders = m[:count]
        t = np.arange(N) / N
        osc = np.exp(2j * np.pi * t[:, None] * orders) / np.sinc(orders / N) ** 2
        h = osc.real @ c[:count, :L].real - osc.imag @ c[:count, :L].imag
        h += constant[:L]
        h *= scale
        source = {
            "artemis": {"method": "experimental carrier fit", "playback_scale": scale},
            "session": cfg,
            "phase_origin_samples": anchor,
            "orders": orders.tolist(),
            "measurement": {"dc": dc},
        }
        bank = Bank(h[:, None, :], fs, period, source=source)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            path = Path(tmp) / "carrier.vir"
            write_vir(path, bank)
            z = predict(exe, path, vx, phase)
            err = finite_db(vy * scale, z)
            row = {"N": N, "L": L, "tones": count, "validation_db": err}
            trials.append(row)
            if err < best - 0.1:
                if candidate.exists():
                    shutil.rmtree(candidate)
                path.rename(candidate)
                best = err
                chosen = row
        del h, bank
    if best > -12:
        raise ValueError(f"Experimental validation inadequate: {best:.2f} dB")
    out = dict(
        session=cfg,
        measurement={
            "dc": dc,
            "noise_rms": float(quiet.std()),
            "return_peak": float(max(abs(y))),
        },
        phase_origin_samples=anchor,
        **chosen,
        trials=trials,
    )
    for key, name, seconds in [
        ("test_db", "Test on new noise", 2),
        ("guitar_db", "Record guitar for A/B", 6),
    ]:
        xx, yy, ph = section(name, seconds)
        z = predict(exe, candidate, xx, ph)
        out[key] = finite_db(yy * scale, z)
        if key == "guitar_db":
            sf.write(work / "original.wav", yy, fs, subtype="FLOAT")
            sf.write(work / "model.wav", z / scale, fs, subtype="FLOAT")
    out["artemis"] = {
        "method": "experimental carrier fit",
        "playback_scale": scale,
        "elapsed_s": time.monotonic() - start,
    }
    store(work / "scores.json", out)
    if max(out["test_db"], out["guitar_db"]) > -10:
        raise ValueError("Experimental carrier failed holdout")


def main():
    action, folder, guitar, renderer = sys.argv[1:]
    work = Path(folder)
    cfg = json.loads((work / "session.json").read_text())
    try:
        if action == "schedule":
            schedule(work, cfg, Path(guitar))
        elif action == "fit":
            fit(work, cfg, Path(renderer))
        else:
            raise RuntimeError(action)
    except Exception as exc:
        (work / "error.txt").write_text(str(exc))
        raise


if __name__ == "__main__":
    main()
