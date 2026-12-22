"""Measure the learned matcher's error on a grid over a stitched ground, and use it to choose settings.

Matching takes most of the time of a flight on a computer without a GPU. The error of a
levelled, north-up picture depends mostly on where it was taken, so a grid of measured errors
can stand in for the matcher while the filter's settings are compared. Final figures use the
matcher itself (`boson_flights.py`).

  grid  measure the errors of one ground
  tune  fly over grounds whose errors were measured, and score several settings on each flight
"""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from boson_flights import SAT, Sthn, prepare


def grid(a, ground):
    import torch
    from PIL import Image

    torch.set_num_threads(a.threads)
    Image.MAX_IMAGE_PIXELS = None
    z = np.load(a.work / f"{ground}.npz")
    m, (r0, r1, c0, c1) = z["m"], z["box"]
    top, left = max(0, r0 - 900), max(0, c0 - 900)
    sat = np.asarray(Image.open(a.data / SAT).convert("RGB").crop((left, top, c1 + 900, r1 + 900)))
    matcher = Sthn(a.sthn, a.weights, sat, (0, 0), 10.0)
    rows = np.arange(max(r0 + 256, 768 + 40), r1 - 256, a.every)
    cols = np.arange(max(c0 + 256, 768 + 40), c1 - 256, a.every)
    err = np.full((len(rows), len(cols), 2), np.nan, np.float32)  # east, north; NaN where refused
    out = a.work / f"errors_{ground}.npz"
    if out.exists() and np.load(out)["err"].shape == err.shape:
        err = np.load(out)["err"]  # carry on with an interrupted run
    for i, r in enumerate(rows):
        if np.isfinite(err[i]).any():
            continue
        rng = np.random.default_rng([1, i])
        for k, c in enumerate(cols):
            q = m[r - 256 : r + 256, c - 256 : c + 256].astype(np.float32)
            if (q > 0).mean() < 0.97:
                continue
            q = np.where(q > 0, q, q[q > 0].mean()).reshape(256, 2, 256, 2).mean((1, 3))
            east, north = c - left - 0.5, top - r + 0.5  # centre of the picture
            guess = rng.uniform(-20, 20, 2)
            found = matcher.match(280 + q * 0.1, east + guess[0], north + guess[1])
            if found is not None:
                err[i, k] = found.east_m - east, found.north_m - north
        np.savez(out, err=err, rows=rows, cols=cols)
        print(ground, f"{i + 1}/{len(rows)} rows of {len(cols)}", flush=True)



class MeasuredErrors:
    """Stands in for the matcher: the true place the patch shows, plus the error measured there."""

    px, gsd_m = 256, 2.0

    def __init__(self, work: Path, ground: str, centre, truth, sigma_m: float):
        z = np.load(work / f"errors_{ground}.npz")
        self.err, self.rows, self.cols = z["err"], z["rows"], z["cols"]
        self.centre, self.truth, self.sigma_m = centre, truth, sigma_m
        self.est = None  # the filter, for the direction the patch was cut in

    def match(self, patch, east_m, north_m):
        from gpsdenied.camera import rot_zyx
        from gpsdenied.estimator import MapMatch

        est, k = self.est, int(np.searchsorted(self.truth.t, self.est.t - 1e-6))
        view, _, agl = est._view()
        aside = np.array([east_m, north_m]) - view - est.x[18:20]
        ray = rot_zyx(*self.truth.rpy[k]) @ est.R.T @ np.array([*aside, -agl])
        spot = self.truth.pos[k, :2] - ray[:2] * self.truth.pos[k, 2] / ray[2]
        r = (self.centre[0] - spot[1] - self.rows[0]) / (self.rows[1] - self.rows[0])
        c = (self.centre[1] + spot[0] - self.cols[0]) / (self.cols[1] - self.cols[0])
        r, c = np.clip(r, 0, len(self.rows) - 1.001), np.clip(c, 0, len(self.cols) - 1.001)
        i, j = int(r), int(c)
        w = np.outer([1 - r + i, r - i], [1 - c + j, c - j])
        e = np.einsum("ij,ijk->k", w, self.err[i : i + 2, j : j + 2])
        return MapMatch(float(spot[0] + e[0]), float(spot[1] + e[1]), self.sigma_m) if np.isfinite(e).all() else None


def fly_all(job):
    from gpsdenied.estimator import EkfConfig, ThermalInertialEkf
    from gpsdenied.evaluate import horizontal_errors

    a, ground, seed = job
    data, _, centre, truth = prepare(a, ground, seed)
    rows = []
    for sigma, shift, length in product(a.sigma, a.shift, a.length):
        matcher = MeasuredErrors(a.work, ground, centre, truth, sigma)
        config = EkfConfig(matcher_min_cover=a.cover, map_shift_m=shift, map_shift_length_m=length)
        est = ThermalInertialEkf(data.camera_model, data.reference_grid, data.dem_grid, data.frame, data.initial_state, config, matcher)
        matcher.est = est
        fixes = [f for e in data.events() if (f := est.process(e)) is not None]
        err = horizontal_errors(data, fixes)
        claim = 2.448 * np.array([f.sigma_h_m for f in fixes])
        rows.append({"ground": ground, "seed": seed, "sigma": sigma, "shift": shift, "length": length,
                     "p95_m": float(np.percentile(err, 95)), "within_claimed": float(np.mean(err <= claim)),
                     "claim_m": float(np.median(claim)), **est.stats})
        r = rows[-1]
        print(f"{ground} {seed:<4} sigma {sigma:>4.0f} shift {shift:>4.1f} over {length:>5.0f} m: p95 {r['p95_m']:>5.1f} m, claims {r['claim_m']:>5.1f} m, "
              f"held {r['within_claimed']:>6.1%}, gated {r['map_gated']}", flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["grid", "tune"])
    ap.add_argument("grounds", nargs="+", help="stitched grounds, such as val0")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--sthn", type=Path)
    ap.add_argument("--weights", type=Path)
    ap.add_argument("--every", type=int, default=80, help="grid: metres between points")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1])
    ap.add_argument("--duration", type=float, default=1800)
    ap.add_argument("--agl", type=float, nargs=2, default=(380, 480))
    ap.add_argument("--hfov", type=float, default=75.0)
    ap.add_argument("--cover", type=float, default=0.85)
    ap.add_argument("--sigma", type=float, nargs="+", default=[10.0])
    ap.add_argument("--shift", type=float, nargs="+", default=[0.0])
    ap.add_argument("--length", type=float, nargs="+", default=[1000.0])
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if a.cmd == "grid":
        for g in a.grounds:
            grid(a, g)
        return
    with ProcessPoolExecutor(a.jobs, mp_context=get_context("spawn")) as pool:
        rows = [r for res in pool.map(fly_all, [(a, g, s) for g in a.grounds for s in a.seeds]) for r in res]
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
