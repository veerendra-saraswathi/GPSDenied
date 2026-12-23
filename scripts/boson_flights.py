"""Simulated flights over real night thermal ground, finding their way on a real satellite map.

The thermal pictures of one Boson-nighttime flight are stitched back into one landscape. The
simulator flies over it with its usual sensor errors, and the filter matches what the camera
sees against the satellite image. Real: the thermal ground, the satellite map, and so how hard
matching is. Simulated: the motion, the sensors, and the camera's noise. The ground is taken as
flat because no elevation model comes with the data; the filter then gets no help from terrain.

  mosaic  stitch each flight of a split
  fly     fly and score
"""

import argparse
import dataclasses
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from itertools import pairwise, product
from multiprocessing import get_context
from pathlib import Path

import numpy as np

SAT = "maps/satellite/20201117_BingSatellite.png"
MODES = ["sthn", "sthn-raw", "current", "no-map"]  # raw: the matcher's constant lean is left in
K_PER_GREY = 0.1  # assumed: the data set is 8-bit, with no temperature scale


def mosaic(data: Path, out: Path, split: str) -> None:
    import h5py

    f = h5py.File(data / f"satellite_0_thermalmapping_135/{split}_queries.h5")
    c = np.array([x.decode().split("@")[1:3] for x in f["image_name"][:]], float).astype(int)
    starts = [0, *(np.flatnonzero(np.diff(c[:, 0]) < 0) + 1), len(c)]  # each flight is listed top to bottom
    for n, (a, b) in enumerate(pairwise(starts)):
        m = np.zeros((c[a:b, 0].max() + 384, c[a:b, 1].max() + 384), np.uint8)
        gap = []
        for i in range(a, b):
            r, k = c[i]
            r0, k0 = max(r - 384, 0), max(k - 384, 0)
            t = m[r0 : r + 384, k0 : k + 384]
            core = t[100:-100, 100:-100]
            if (core > 0).all() and (t > 0).mean() > 0.97:
                continue
            q = f["image_data"][i][r0 - r + 384 :, k0 - k + 384 :, 0]
            both = (t > 0) & (q > 0)
            if both.any():
                gap.append(np.abs(t[both].astype(int) - q[both]).mean())
            t[t == 0] = q[t == 0]
        west = int(c[a:b, 1].min())  # nothing was flown west of the first column of tiles
        rows = np.flatnonzero((m[:, west:] > 0).mean(1) > 0.9)
        cols = np.flatnonzero((m[rows[0] : rows[-1]] > 0).mean(0) > 0.9)
        box = [int(x) for x in (rows[0], rows[-1], cols[0], cols[-1])]
        full = (m[box[0] : box[1], box[2] : box[3]] > 0).mean()
        print(split, n, "box", box, f"filled {full:.3f}, tiles differ by {np.mean(gap):.2f} grey levels", flush=True)
        np.savez(out / f"{split}{n}.npz", m=m, box=box)


class Sthn:
    """The dataset authors' matcher behind the filter's MapMatcher interface."""

    px, gsd_m, map_px = 256, 2.0, 1536

    def __init__(self, code: Path, weights: Path, satellite: np.ndarray, centre, sigma_m: float, lean=(0.0, 0.0),
                 half: bool = False):
        import torch

        sys.path.insert(0, str(Path(__file__).parent))
        from boson_learned import load_sthn, tensor

        self.torch, self.tensor, self.net = torch, tensor, load_sthn(code, weights)
        self.sat, self.centre = satellite, centre  # centre: (row, col) of the local frame's origin
        self.sigma_m = sigma_m
        self.lean = lean  # constant error of the matcher (east, north), measured on other flights
        # Half precision, where the network allows it: faster on a GPU, to be checked with matcher_check.py.
        gpu = torch.cuda.is_available()
        self.mixed = torch.autocast("cuda" if gpu else "cpu", torch.float16 if gpu else torch.bfloat16, enabled=half)
        self.log: list[tuple[float, ...]] = []

    def match(self, patch, east_m, north_m):
        from gpsdenied.estimator import MapMatch

        torch, half = self.torch, self.map_px // 2
        r0 = round(self.centre[0] - north_m) - half
        c0 = round(self.centre[1] + east_m) - half
        if r0 < 0 or c0 < 0 or r0 + 2 * half > self.sat.shape[0] or c0 + 2 * half > self.sat.shape[1]:
            return None
        grey = np.clip(126 + (patch - patch.mean()) / K_PER_GREY, 0, 255).astype(np.float32)
        with torch.inference_mode(), self.mixed:
            w = self.tensor(self.sat[r0 : r0 + 2 * half, c0 : c0 + 2 * half]).permute(2, 0, 1)[None]
            q = self.tensor(grey)[None, None].expand(1, 3, -1, -1)
            d = self.net(w, q)[0].float().cpu().numpy()  # (x or y, corner row, corner col), 6 m per unit
        x, y = (d.mean((1, 2)) + 128) * self.map_px / 256 - 0.5
        right = (d[:, 0, 1] - d[:, 0, 0] + d[:, 1, 1] - d[:, 1, 0]) / 2 + (255, 0)
        down = (d[:, 1, 0] - d[:, 0, 0] + d[:, 1, 1] - d[:, 0, 1]) / 2 + (0, 255)
        true = 255 / 3  # the patch covers a third of the map shown
        turn = float(np.arctan2(down[0] - right[1], right[0] + down[1]))
        east, north = c0 + x - self.centre[1], self.centre[0] - (r0 + y)
        scale = [np.hypot(*right) / true - 1, np.hypot(*down) / true - 1]
        self.log.append((east_m, north_m, east, north, turn, *scale))
        if max(np.abs(scale)) > 0.1 or abs(turn) > 0.15:
            return None
        return MapMatch(float(east) - self.lean[0], float(north) - self.lean[1], self.sigma_m)


def scene(a, name: str, seed: int):
    """What one flight flies over: (terrain, reference, thermal ground), its true path, the satellite
    image, and the (row, col) of the local origin in it."""
    from PIL import Image

    from gpsdenied.maps import GeoGrid
    from gpsdenied.realdata import grey, shrink
    from gpsdenied.trajectory import fly

    Image.MAX_IMAGE_PIXELS = None
    z = np.load(a.work / f"{name}.npz")
    m, (r0, r1, c0, c1) = z["m"], z["box"]
    sat = np.asarray(Image.open(a.data / SAT).convert("RGB"))
    centre = ((r0 + r1) // 2, (c0 + c1) // 2)
    # Turning room so that the camera never looks past the landscape or the map.
    top, bottom = max(r0 + 560, 768 + 200), r1 - 560
    left, right = c0 + 600, c1 - 600
    m = np.where(m > 0, m, np.median(m[m > 0])).astype(np.float32)
    world = GeoGrid(280 + (m - 126) * K_PER_GREY, 1.0, float(-centre[1]), float(centre[0]))
    lo_c, lo_r = c0 - 600, 0
    ref = shrink(grey(sat[lo_r : r1 + 900, lo_c : c1 + 600]), 3)
    grid = {"gsd_m": 3.0, "east0_m": float(lo_c + 1 - centre[1]), "north0_m": float(centre[0] - lo_r - 1)}
    dem, ref = GeoGrid(np.zeros_like(ref), **grid), GeoGrid(ref, **grid)
    area = GeoGrid(np.zeros(((bottom - top) // 10, (right - left) // 10), np.float32), 10.0, float(left - centre[1]), float(centre[0] - top))
    e0, _, n0, _ = area.bounds
    truth = fly(area, a.duration, 50, np.random.default_rng([seed, 9]), (e0 + 30, n0 + 30), agl_range=tuple(a.agl), margin_m=30.0)
    return (dem, ref, world), truth, sat, centre


def prepare(a, name: str, seed: int):
    """The sensor data of one flight, the satellite image, the (row, col) of the local origin in it, and the path.

    The frames of 30 minutes take 1.8 GB, so they are kept in a temporary file, not in memory."""
    from gpsdenied.camera import Camera
    from gpsdenied.simulate import SimConfig, simulate

    grids, truth, sat, centre = scene(a, name, seed)
    data = simulate(SimConfig(seed=seed, duration_s=a.duration), grids, truth, Camera(320, a.hfov))
    with tempfile.TemporaryDirectory() as d:
        np.save(f"{d}/frames.npy", data.frames)
        frames = np.load(f"{d}/frames.npy", mmap_mode="r")  # stays readable once the file's name is gone
    return dataclasses.replace(data, frames=frames), sat, centre, truth


def one(job):
    from gpsdenied.estimator import EkfConfig
    from gpsdenied.evaluate import evaluate

    a, name, seed = job
    if a.threads:
        import torch

        torch.set_num_threads(a.threads)
    data, sat, centre, _ = prepare(a, name, seed)
    out = []
    for mode, sigma, shift in [(m, s, d) for m in a.modes for s, d in (product(a.sigma, a.shift) if m.startswith("sthn") else [(0.0, 0.0)])]:
        matcher = Sthn(a.sthn, a.weights, sat, centre, sigma, a.lean if mode == "sthn" else (0.0, 0.0)) if mode.startswith("sthn") else None
        rep = evaluate(data, EkfConfig(use_map=mode != "no-map", matcher_min_cover=a.cover, map_shift_m=shift, map_shift_length_m=a.shift_length), matcher)
        out.append({"ground": name, "seed": seed, "mode": mode, "match_sigma_m": sigma, "map_shift_m": shift, **rep.as_dict()})
        if matcher:
            np.save(a.work / f"log_{name}_{seed}.npy", np.array(matcher.log))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["mosaic", "fly"])
    ap.add_argument("names", nargs="+", help="mosaic: splits; fly: stitched grounds such as test1")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--sthn", type=Path)
    ap.add_argument("--weights", type=Path)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1])
    ap.add_argument("--duration", type=float, default=1800)
    ap.add_argument("--agl", type=float, nargs=2, default=(380, 480))
    ap.add_argument("--hfov", type=float, default=75.0, help="the matcher needs 512 m of ground in view")
    ap.add_argument("--sigma", type=float, nargs="+", default=[10.0], help="metres, each axis, trusted to one match; several to compare")
    ap.add_argument("--shift", type=float, nargs="+", default=[5.0],
                    help="metres, each axis, the map may be out by; several to compare. Chosen on the validation grounds")
    ap.add_argument("--shift-length", type=float, default=5000.0, help="metres over which that changes")
    ap.add_argument("--lean", type=float, nargs=2, default=(0.0, 0.0), metavar=("EAST", "NORTH"),
                    help="constant error to remove from matches, metres; -4.2 -1.4 fits the validation grounds but not the test grounds")
    ap.add_argument("--cover", type=float, default=0.85, help="part of the patch that must be in view")
    ap.add_argument("--modes", nargs="+", default=MODES, choices=MODES)
    ap.add_argument("--threads", type=int, default=0, help="for the matcher on a CPU; 0: its own choice")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if a.cmd == "mosaic":
        for s in a.names:
            mosaic(a.data, a.work, s)
        return
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    rows = []
    print("ground seed mode   sigma shift range_km  rms   p50   p95    max  <=10m claimed95 realtime result", flush=True)
    with ProcessPoolExecutor(a.jobs, mp_context=get_context("spawn")) as pool:
        for res in pool.map(one, [(a, n, s) for n in a.names for s in a.seeds]):
            for r in res:
                rows.append(r)
                print(f"{r['ground']:<6} {r['seed']:<4} {r['mode']:<8} {r['match_sigma_m']:>4.0f} {r['map_shift_m']:>5.1f} {r['range_km']:>6.1f} {r['rms_m']:>7.1f} {r['p50_m']:>5.1f} "
                      f"{r['p95_m']:>6.1f} {r['max_m']:>6.1f} {r['within_10m']:>6.1%} {r['within_claimed']:>8.1%} "
                      f"{r['realtime_factor']:>7.0f}x {'PASS' if r['passed'] else 'FAIL'} {r['stats']}", flush=True)
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
