# SPDX-License-Identifier: GPL-2.0-or-later
"""Reproduce the three workstation experiments on the archived Set 3 measurements.

The frequency seeds, lag ranges and probe schedules below came from these
recordings. They are specific to this study. They are deliberately separate
from Houston's automatic capture path. No pedal control or gallery access.
"""

import argparse
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np
from modulation_quality import calibration, colour_filter, filter_rows
from modulation_rotary import FS, design, extract, solve
from scipy.interpolate import CubicSpline
from scipy.ndimage import gaussian_filter1d, map_coordinates
from scipy.optimize import minimize_scalar
from scipy.signal import lfilter
from vir.bank import Bank, write_vir
from vir.characterise import finite_db
from vir.measured import harmonics
from vir.studio_worker import predict, store


def render(b, x, phase, renderer):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "b.vir"
        write_vir(path, b)
        return predict(renderer, path, x, phase)


def model(a, hz, N, L):
    a = a[:, :L]
    t = np.arange(N) / N
    u = np.arange(1, len(a) // 2 + 1)
    return Bank(
        (a[0] + harmonics(t, u) @ (a[1:] / np.repeat(np.sinc(u / N) ** 2, 2)[:, None]))[
            :, None, :
        ],
        FS,
        FS / hz,
    )


def choose(p, renderer):
    """Select the single-speaker model using only the second validation second."""
    c, x, y, _dc, t, raw, amp = extract(p)
    hz = c["clock"]["hz"]

    def loss(r):
        a = design(t, [r], [20])[0] * amp[:, None]
        b = a.T @ raw[:, :1050:5]
        return -(b * np.linalg.solve(a.T @ a, b)).sum()

    fit = minimize_scalar(
        loss,
        bounds=(hz - 0.0002, hz + 0.0002),
        method="bounded",
        options={"xatol": 1e-12},
    )
    print("rates", hz, fit.x, flush=True)
    r = float(fit.x)
    j = c["sections"]["Select N and L"]
    s = slice(j, j + 96000)
    v = x[s]
    target = y[s]
    results = []
    for count in [26, 48, 80]:
        a = solve(t, raw, amp, [r], (count,))
        for length in sorted({1536, c["L"]}):
            b = model(a, r, 512, length)
            z = render(b, v, 0, renderer)
            for filt in ["none", "gain", "fir"]:
                if filt == "none":
                    bank = b
                elif filt == "gain":
                    bank = replace(
                        b, ir=b.ir * ((z[:FS] @ target[:FS]) / (z[:FS] @ z[:FS]))
                    )
                else:
                    bank = replace(b, ir=filter_rows(b.ir, *colour_filter(target, z)))
                out = render(bank, v, 0, renderer) if filt != "none" else z
                val = finite_db(target[FS:], out[FS:])

                def low(z):
                    return lfilter([1, -0.5], [1, -0.989], z)

                ba = finite_db(low(target[FS:]), low(out[FS:]))
                results.append((val + ba, val, ba, count, length, filt, bank))
    results.sort(key=lambda x: x[0])
    for row in results[:6]:
        print("result", row[:-1], flush=True)
    return results[0], results


def matrix(t, r, cnt):
    f = np.concatenate([a * np.arange(1, k + 1, 2) for a, k in zip(r, cnt)])
    z = t[:, None] * 2 * np.pi * f
    return np.c_[np.ones(len(t)), np.cos(z), np.sin(z)]


def fit(r, cnt, t, lag, winner=None, steps=25):
    a, b = [matrix(t + v / FS, r, cnt) for v in lag.T]
    if winner is None:
        rng = np.random.default_rng(309)
        choices = [np.zeros(len(a), dtype=bool)] + [
            rng.random(len(a)) > 0.5 for _ in range(25)
        ]
    else:
        choices = [winner]
    best = (1e9, None, None)
    for m in choices:
        for _ in range(steps):
            p = np.where(m[:, None], a, b)
            q = np.where(m[:, None], b, a)
            l1, l2 = np.where(m[:, None], lag, lag[:, ::-1]).T
            x1 = np.linalg.lstsq(p, l1, rcond=None)[0]
            x2 = np.linalg.lstsq(q, l2, rcond=None)[0]
            err1 = (a @ x1 - lag[:, 0]) ** 2 + (b @ x2 - lag[:, 1]) ** 2
            err2 = (b @ x1 - lag[:, 1]) ** 2 + (a @ x2 - lag[:, 0]) ** 2
            new = err1 < err2
            if np.array_equal(m, new):
                break
            m = new
        err = np.sqrt(np.mean(np.minimum(err1, err2)) / 2)
        if err < best[0]:
            best = (err, m, np.stack([x1, x2]))
    return best


def optimize(t, lag):
    r = [0.1695, 1.448, 4.65]
    cnt = [9, 7, 5]
    m = None
    for j in range(4):
        for k in range(len(r)):
            if m is None:
                m = fit(r, cnt, t, lag)[1]

            def loss(h, k=k, m=m):
                v = r.copy()
                v[k] = h
                return fit(v, cnt, t, lag, m, 2)[0]

            opt = minimize_scalar(
                loss,
                bounds=(r[k] - 0.001, r[k] + 0.001),
                method="bounded",
                options={"xatol": 1e-10},
            )
            r[k] = float(opt.x)
        err, m, co = fit(r, cnt, t, lag, m)
        print(
            "fitted",
            r,
            err,
            np.round(co[:, 0], 2),
            np.round(np.hypot(*np.split(co[:, 1:], 2, axis=1)), 2),
            flush=True,
        )
    return r, cnt, m, co


def alltracks(p):
    """Find pairs of impulse peaks with enough separation for sub-sample timing."""
    c, x, y, _dc, t, raw, amp = extract(p)
    ref = c["sections"]["Select N and L"]
    for e in c["motion"][1:]:
        starts = e["frame"] + np.arange(6, e["count"] - 4) * e["stride"]
        t = np.r_[t, (starts - ref) / FS]
        amp = np.r_[amp, x[starts]]
        raw = np.vstack([raw[:, :550], y[starts[:, None] + np.arange(550)]])
    r = (raw / amp[:, None])[:, 315:550]
    i = (-r).argmax(1)
    j = (-r * (abs(np.arange(r.shape[1]) - i[:, None]) > 8)).argmax(1)
    ij = np.sort(np.c_[i, j], axis=1)
    rows = np.arange(len(r))[:, None]
    valid = np.max(r[rows, ij], axis=1) < -0.13
    mid = r[rows, ij]
    prev = r[rows, ij - 1]
    after = r[rows, ij + 1]
    lag = ij + 315 + (prev - after) / 2 / (prev + after - 2 * mid)
    return t[valid], lag[valid]


def basis(t, r, cnt):
    inter = [
        r[j] + sgn * r[k] for j in range(3) for k in range(j + 1, 3) for sgn in (1, -1)
    ]
    freq = np.r_[
        np.concatenate([a * np.arange(1, n + 1) for a, n in zip(r, cnt)]), inter
    ]
    ph = t[:, None] * 2 * np.pi * freq
    return np.c_[np.ones(len(t)), np.cos(ph), np.sin(ph)]


def precise(p):
    t, lag = alltracks(p)
    r, cnt, m, co = optimize(t, lag)
    order = np.where(m[:, None], lag, lag[:, ::-1])
    cnt = [13, 8, 5]

    def solve(r):
        errors = []
        params = []
        for v in order.T:
            a = basis(t + v / FS, r, cnt)
            keep = np.ones(len(t), bool)
            for th in [0.35, 0.22, 0.15]:
                b = np.linalg.lstsq(a[keep], v[keep], rcond=None)[0]
                z = v - a @ b
                keep = abs(z) < th
            params.append(b)
            errors.extend(z.clip(-0.25, 0.25))
        return np.mean(np.array(errors) ** 2), np.stack(params)

    for step in range(2):
        for k in range(3):

            def f(h, k=k):
                v = r.copy()
                v[k] = h
                return solve(v)[0]

            res = minimize_scalar(
                f,
                bounds=(r[k] - 0.00002, r[k] + 0.00002),
                method="bounded",
                options={"xatol": 1e-11},
            )
            r[k] = float(res.x)
    err, co = solve(r)
    print("robust rms", r, err**0.5)
    return r, cnt, co


def cycle(h):
    # Place the seam outside the scoring windows and minimise motion discontinuity.
    times = np.arange(12.2, 32, 0.001)
    a = timing(h, times)
    speed = (timing(h, times + 0.0005) - timing(h, times - 0.0005)) / 0.001
    z = timing(h, np.array([0, 0.0001, -0.0001]))
    s0 = (z[:, 1] - z[:, 2]) / 0.0002
    loss = ((a - z[:, 0, None]) ** 2 + ((speed - s0[:, None]) * 0.012) ** 2).sum(0)
    return float(times[loss.argmin()])


def timing(h, t):
    r, cnt, co = h
    return (basis(t, r, cnt) @ co.T).T


def multitrain(p, h, n=1):
    """Fit the direct path and two moving voices with coarser taps for long tails."""
    c, x, y, _dc, _t, _raw, _amp = extract(p)
    j = c["sections"]["Select N and L"]
    N = n * FS
    v = x[j : j + N]
    target = y[j : j + N]
    tt = np.arange(N)
    parts = []
    G = []
    length = 2048
    for i, lag in enumerate([np.zeros(N), *timing(h, tt / FS)]):
        grids = (
            [
                (0, range(64, 218)),
                (3, range(218, 466, 5)),
                (8, range(466, 960, 13)),
                (20, range(960, 1990, 34)),
            ]
            if i == 0
            else [
                (0, range(-24, 55)),
                (2, range(55, 161, 3)),
                (6, range(161, 407, 10)),
                (14, range(407, 985, 23)),
                (28, range(985, 1440, 45)),
            ]
        )
        pre = 0 if i == 0 else 40
        gs = []
        for sigma, off in grids:
            g = np.zeros((len(off), length if i == 0 else 1536))
            g[np.arange(len(off)), np.array(off) + pre] = 1
            u = v
            if sigma:
                g = gaussian_filter1d(g, sigma, axis=1, mode="constant")
                u = gaussian_filter1d(v, sigma, mode="constant")
            norm = np.linalg.norm(g, axis=1)
            gs.append(g / norm[:, None])
            pos = tt[:, None] - lag[:, None] - np.array(off)
            parts.append(map_coordinates(u, [pos], order=3, mode="constant") / norm)
        G.append(np.concatenate(gs))
    A = np.concatenate(parts, axis=1)

    cov = A.T @ A
    wt = np.linalg.solve(
        cov + np.eye(len(cov)) * np.diag(cov).mean() * 0.00001, A.T @ target
    )
    dry, w1, w2 = [
        v @ g
        for v, g in zip(
            np.split(wt, np.cumsum([len(g) for g in G])[:-1]), G, strict=True
        )
    ]
    return np.arange(length), np.arange(1536) - 40, dry, np.stack([w1, w2])


def make(h, param, n, secs):
    _b, k, d, wet = param
    ir = np.tile(d, (n, 1))
    times = np.arange(n) / n * secs
    val = timing(h, times)
    edge = round(n * 0.12 / secs)
    delta = timing(h, times[-edge:] - secs) - val[:, -edge:]
    val[:, -edge:] += delta * (0.5 + 0.5 * np.cos(np.pi * np.arange(-edge, 0) / edge))
    for lag, row in zip(val, wet):
        at = np.rint(lag).astype(int)
        for j in range(0, n, 512):
            sl = slice(j, j + 512)
            wave = np.fft.irfft(
                np.fft.rfft(row)[None, :]
                * np.exp(
                    -2j * np.pi * (lag[sl] - at[sl])[:, None] * np.fft.rfftfreq(len(k))
                )
            )
            ir[np.arange(n)[sl, None], at[sl, None] + k] += wave
    return Bank(ir[:, None, :], FS, secs * FS)


def delays(p):
    c, x, y, _dc, t, raw, amp = extract(p)
    start = c["sections"]["Select N and L"]
    times = [t]
    rows = [raw[:, 220:345] / amp[:, None]]
    for e in c["motion"]:
        j = e["frame"] + np.arange(4, e["count"] - 4) * e["stride"]
        times.append((j - start) / FS)
        rows.append(y[j[:, None] + np.arange(220, 345)] / x[j, None])
    ans = []
    for u, z in zip(times, rows):
        a = abs(z).argmax(1)
        i = np.arange(len(u))
        left = z[i, a - 1]
        m = z[i, a]
        r = z[i, a + 1]
        peak = a + 220 + (left - r) / 2 / (left + r - 2 * m)

        # Circularly align the band-limited impulse with the ensemble.
        def shift(b, v):
            return np.fft.irfft(
                np.fft.rfft(b, axis=1)
                * np.exp(2j * np.pi * v[:, None] * np.fft.rfftfreq(b.shape[1])),
                n=b.shape[1],
            )

        for k in range(3):
            aligned = shift(z, peak - 300)
            avg = aligned.mean(0)
            grad = np.fft.irfft(
                np.fft.rfft(avg) * 2j * np.pi * np.fft.rfftfreq(len(avg)), n=len(avg)
            )
            peak -= ((aligned - avg) @ grad) / (grad @ grad)
        ans.append((u + peak / FS, peak))
    return ans


def curve(p):
    d = delays(p)
    t, y = [np.concatenate(v) for v in zip(*d)]
    # Three highly repeatable components and a 20 second nominal cycle.
    f = np.array([0.1, 0.2, 0.3, 2.35, 4.70, 7.05, 6.0, 12.0, 18.0])

    def features(t):
        return np.c_[np.ones(len(t)), harmonics(t, f)]

    mat = features(t)
    coef = np.linalg.lstsq(mat, y, rcond=None)[0]
    print("weights", np.round(coef, 3))
    tt = np.arange(8192) * 20.0 / 8192
    slow = features(tt) @ coef
    # Preserve flutter from the densely sampled delay measurements. Exclude
    # long gaps between sample rates by joining two contiguous sections.
    residual = []
    for x, z in d[1:]:
        v = z - features(x) @ coef
        residual.append(
            CubicSpline(x, v)(np.arange(x[0] + 0.025, x[-1] - 0.025, 20 / 8192))
        )

    # Crossfade the boundaries of measured fragments.
    n = 245

    def join(a, b):
        w = 0.5 - 0.5 * np.cos(np.pi * np.arange(n) / (n - 1))
        return np.r_[a[:-n], a[-n:] * (1 - w) + b[:n] * w, b[n:]]

    a = join(residual[0], residual[1])
    a = join(a, residual[2])

    # Use training statistics only for selecting a representative stretch.
    def feat(x):
        return np.array(
            [
                np.std(x),
                np.mean(x),
                np.std(np.diff(x)) * 80,
                np.std(np.diff(x, 2)) * 60,
                np.percentile(x, 5),
                np.percentile(x, 95),
            ]
        )

    target = np.mean([feat(x) for x in residual], 0)
    wins = []
    for start in range(0, len(a) - 8192 - n, 20):
        v = a[start : start + 8192 + n]
        z = join(v, v[:n])[-8192:]
        wins.append((np.linalg.norm(feat(z) - target), start, z))
    _score, at, z = min(wins)
    print(
        "delay sd, residual, fitted",
        y.std(),
        np.std(y - mat @ coef),
        np.std(z),
        at,
        "peak jump",
        abs(np.diff(np.r_[z, z[0]])).max(),
    )
    return (
        slow,
        z,
        {
            "components_hz": f.tolist(),
            "coefficients": coef.tolist(),
            "residual_index": at,
        },
    )


def templates(p):
    _c, _x, _y, _dc, _t, raw, amp = extract(p)
    _u, lag = delays(p)[0]
    vals = raw[:, :2048] / amp[:, None]

    def shift(a, d):
        return np.fft.irfft(
            np.fft.rfft(a, axis=1)
            * np.exp(2j * np.pi * d[:, None] * np.fft.rfftfreq(a.shape[1])),
            axis=1,
        )

    aligned = shift(vals, lag - 300)
    for a in np.split(aligned, 2):
        print(
            "aligned energy dB",
            round(20 * np.log10(np.linalg.norm(a.mean(0))), 3),
            finite_db(a, np.broadcast_to(a.mean(0), a.shape)),
        )
    a, b = np.split(aligned, 2)
    h = a.mean(0)
    loud = b.mean(0)
    print("match", finite_db(h, loud))
    return h, loud


def bank(h, d):
    n = len(d)
    ir = np.empty((n, len(h)))
    f = np.fft.rfftfreq(len(h))
    for i in range(0, n, 512):
        sl = slice(i, i + 512)
        ir[sl] = np.fft.irfft(
            np.fft.rfft(h) * np.exp(-2j * np.pi * (d[sl, None] - 300) * f), axis=1
        )
    return Bank(ir[:, None, :].copy(), FS, 20 * FS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("effect", choices=["rotary", "chorus", "reel"])
    parser.add_argument("source", type=Path)
    parser.add_argument("renderer", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    p = args.source
    if args.output.exists():
        parser.error("Choose a new output directory")
    if args.effect == "rotary":
        winner, _ = choose(p, args.renderer)
        result = winner[-1]
    elif args.effect == "chorus":
        h = precise(p)
        result = make(h, multitrain(p, h), 14336, round(cycle(h), 3))
    else:
        quiet, loud = templates(p)
        motion, flutter, _ = curve(p)
        result = bank(0.2 * quiet + 0.8 * loud, motion + flutter)
    cfg, x, y, _, _, _, _ = extract(p)
    origin = cfg["sections"]["Select N and L"]
    scale = calibration(p, cfg)
    result.ir *= scale
    result.source.update(phase_origin_samples=origin, artemis={"playback_scale": scale})
    write_vir(args.output, result)
    scores = {}
    for name, seconds in [
        ("Select N and L", 2),
        ("Test on new noise", 2),
        ("Record guitar for A/B", 6),
    ]:
        j = cfg["sections"][name]
        sl = slice(j, j + seconds * FS)
        z = predict(
            args.renderer, args.output, x[sl], (j - origin) / result.period_samples
        )
        scores[name] = finite_db(y[sl] * scale, z)
    store(args.output / "replay.json", scores)
    print(scores)


if __name__ == "__main__":
    main()
