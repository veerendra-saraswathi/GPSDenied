"""Find a crop of a thermal picture in the visible picture taken at the same moment.

A quick check of which matching methods survive the change from thermal to visible light, on
DroneVehicle pairs (not in this repository: the publisher states no licence). There are no map
positions, so errors are in pixels, and the pairs are easier than a satellite map: same moment,
same drone, same viewpoint. Two pictures of a pair can be a few pixels out of line with each
other, so read the 10 px column, not small differences in the median.

Run the learned matcher (XFeat, Apache-2.0) from a Python that has torch, with --xfeat <checkout>.
"""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image

from gpsdenied.correlate import high_pass
from gpsdenied.realdata import correlation, edges

DAY = 90  # mean brightness of the visible picture


def load(path):
    return np.asarray(Image.open(path).convert("L"), np.float32)


def cases(folder: Path, size: int):
    """The same random crop for every method."""
    for i, p in enumerate(sorted((folder / "rgb").glob("*.jpg"))):
        ir, vis = load(folder / "ir" / p.name), load(p)
        rng = np.random.default_rng([i, size])
        r, c = (int(rng.integers(0, n - size + 1)) for n in ir.shape)
        yield p.name, ir[r : r + size, c : c + size], vis, (r, c)


def correlate_all(size, case):
    name, crop, vis, (r, c) = case
    out = []
    for method, prep in (("current", partial(high_pass, k=10)), ("edges", edges)):
        rr, cc, _, distinct = correlation(prep, 3, size)(crop, vis)
        out.append((method, name, float(vis.mean()), float(np.hypot(rr - r, cc - c)), float(distinct)))
    return out


def xfeat_all(checkout, size, folder):
    import sys

    sys.path.insert(0, str(checkout))
    import torch
    from modules.xfeat import XFeat

    torch.set_num_threads(2)
    net, out = XFeat(), []
    for name, crop, vis, (r, c) in cases(folder, size):
        a, b = (np.repeat(x.astype(np.uint8)[..., None], 3, 2) for x in (crop, vis))
        p, q = net.match_xfeat(a, b, top_k=4096)
        d = np.asarray(q) - np.asarray(p)  # x, y shift of each match; the truth is one common shift
        best, votes = np.array([1e3, 1e3]), 0
        if len(d):
            h, ex, ey = np.histogram2d(d[:, 0], d[:, 1], bins=(np.arange(-640, 641, 8), np.arange(-512, 513, 8)))
            h = sum(np.roll(h, (i, j), (0, 1)) for i in (-1, 0, 1) for j in (-1, 0, 1))  # 24 px neighbourhoods
            k = np.unravel_index(h.argmax(), h.shape)
            centre = np.array([ex[k[0]] + 4, ey[k[1]] + 4])
            near = d[np.abs(d - centre).max(1) <= 12]
            best, votes = np.median(near, 0), len(near)
        out.append(("xfeat", name, float(vis.mean()), float(np.hypot(best[1] - r, best[0] - c)), float(votes)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--sizes", type=int, nargs="+", default=[192, 384])
    ap.add_argument("--xfeat", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    result = []
    print(f"{'crop':>5} {'method':<8} {'light':<6} {'n':>4} {'median':>8} {'<=10 px':>8} {'<=25 px':>8}")
    for size in a.sizes:
        if a.xfeat:
            rows = xfeat_all(a.xfeat, size, a.folder)
        else:
            with ProcessPoolExecutor(a.jobs) as pool:
                rows = [x for xs in pool.map(partial(correlate_all, size), cases(a.folder, size), chunksize=8) for x in xs]
        for method in dict.fromkeys(x[0] for x in rows):
            for light in ("day", "night"):
                sel = [x for x in rows if x[0] == method and (x[2] >= DAY) == (light == "day")]
                e = np.array([x[3] for x in sel])
                s = {"crop_px": size, "method": method, "light": light, "n": len(e), "median_px": round(float(np.median(e)), 1),
                     "within_10px": round(float(np.mean(e <= 10)), 3), "within_25px": round(float(np.mean(e <= 25)), 3)}
                result.append(s)
                print(f"{size:>5} {method:<8} {light:<6} {len(e):>4} {s['median_px']:>8} {s['within_10px']:>8.1%} {s['within_25px']:>8.1%}")
    if a.json:
        a.json.write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
