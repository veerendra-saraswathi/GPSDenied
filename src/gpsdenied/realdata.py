"""Map matching on real night thermal images: how often it finds the right place, and how far off.

Reads the Boson-nighttime layout (Xiao et al., RA-L 2024): thermal crops of 768 x 768 px at
about 1 m per pixel, of which the centre 512 are matched, in `<split>_queries.h5`, each named `@row@col` for its centre on one large
satellite image. For every query a search window is cut from the satellite image around a
deliberately wrong prior position, and each method says where the query lies in it.

The queries are cut from stitched, georeferenced thermal maps, not single raw frames, so
levelling and scale are already right and the truth is only as good as that stitching.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .correlate import box_blur, high_pass, ncc_match

QUERY_PX = 512
Matcher = Callable[[np.ndarray, np.ndarray], tuple[float, float, float, float]]


def shrink(a: np.ndarray, k: int) -> np.ndarray:
    """Mean over k x k blocks; a partial block at the far edge is dropped."""
    r, c = a.shape[0] // k, a.shape[1] // k
    return a[: r * k, : c * k].astype(np.float32).reshape(r, k, c, k).mean((1, 3))


def edges(a: np.ndarray) -> np.ndarray:
    """Edge strength, evened out locally. It ignores which side of an edge is brighter, which
    night thermal and daylight images often disagree about."""
    a = box_blur(a, 1)
    gr, gc = np.gradient(a)
    g = np.hypot(gr, gc)
    return g / (box_blur(g, 12) + 0.1 * g.mean() + 1e-6)


def correlation(prepare: Callable[[np.ndarray], np.ndarray], metres_per_px: int, size_m: int) -> Matcher:
    """Match the central size_m of the query. Returns (row, col) of the query's top-left corner
    in the window, the correlation, and how far it stands above the next-best place."""

    def match(query: np.ndarray, window: np.ndarray):
        cut = (query.shape[0] - size_m) // 2
        t = prepare(shrink(query[cut : cut + size_m, cut : cut + size_m], metres_per_px))
        m = ncc_match(prepare(shrink(window, metres_per_px)), t)
        half = (np.array(t.shape) - 1) / 2
        return (m.row - half[0]) * metres_per_px - cut, (m.col - half[1]) * metres_per_px - cut, m.score, m.distinct

    return match


METHODS: dict[str, Matcher] = {
    "current-192m": correlation(lambda a: high_pass(a, 10), 3, 192),  # what the estimator does today
    "current-512m": correlation(lambda a: high_pass(a, 10), 3, 510),
    "edges-192m": correlation(edges, 3, 192),
    "edges-512m": correlation(edges, 3, 510),
}


def common_shift(d: np.ndarray, reach: int, bin_px: int = 8) -> tuple[np.ndarray, int]:
    """The (x, y) shift most point matches agree on, and how many do."""
    if not len(d):
        return np.array([1e4, 1e4]), 0
    b = np.arange(-reach, reach + bin_px, bin_px)
    h, _, _ = np.histogram2d(d[:, 0], d[:, 1], bins=(b, b))
    h = sum(np.roll(h, (i, j), (0, 1)) for i in (-1, 0, 1) for j in (-1, 0, 1))
    k = np.unravel_index(h.argmax(), h.shape)
    centre = np.array([b[k[0]], b[k[1]]]) + bin_px / 2
    near = d[np.abs(d - centre).max(1) <= 1.5 * bin_px]
    return (np.median(near, 0), len(near)) if len(near) else (np.array([1e4, 1e4]), 0)


def grey(a: np.ndarray) -> np.ndarray:
    return a if a.ndim == 2 else a[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)


class Pairs:
    """Queries with the satellite window around a wrong prior, the same for every method."""

    def __init__(self, queries: Path, satellite: Path, search_m: int, margin_m: int | None = None):
        import h5py
        from PIL import Image

        Image.MAX_IMAGE_PIXELS = None
        self.h5 = h5py.File(queries, "r")
        self.centres = np.array([n.decode().split("@")[1:3] for n in self.h5["image_name"][:]], float)
        self.map = np.asarray(Image.open(satellite).convert("RGB"))
        self.search = search_m
        self.margin = margin_m or search_m  # map shown around the query's size; learned matchers need a fixed amount

    def __len__(self) -> int:
        return len(self.centres)

    def get(self, i: int):
        """(query RGB/grey, window RGB, true top-left corner in the window); None off the map."""
        rng = np.random.default_rng([i, self.search])
        off = np.round(rng.uniform(-self.search, self.search, 2)).astype(int)
        half = QUERY_PX // 2 + self.margin
        r, c = self.centres[i].astype(int) - off  # the window's centre: the wrong prior
        if r < half or c < half or r + half > self.map.shape[0] or c + half > self.map.shape[1]:
            return None
        query = self.h5["image_data"][i]
        cut = (query.shape[0] - QUERY_PX) // 2  # stored larger than the part that is matched
        query = query[cut : cut + QUERY_PX, cut : cut + QUERY_PX]
        return query, self.map[r - half : r + half, c - half : c + half], off + self.margin


_pairs: Pairs | None = None


def _open(*args) -> None:
    global _pairs
    _pairs = Pairs(*args)


def _score(job) -> list[dict]:
    i, names = job
    item = _pairs.get(i)
    if item is None:
        return []
    query, window, truth = item
    q, w = grey(query), grey(window)
    out = []
    for name in names:
        r, c, score, distinct = METHODS[name](q, w)
        out.append({"i": i, "method": name, "error_m": float(np.hypot(r - truth[0], c - truth[1])), "score": score, "distinct": distinct})
    return out


def summarise(rows: list[dict]) -> list[dict]:
    """One line a method. `kept` applies the best cut on distinctness that leaves at most 1 % of
    the kept matches wrong by over 25 m: what a filter could safely be given."""
    out = []
    for name in dict.fromkeys(r["method"] for r in rows):
        e = np.array([r["error_m"] for r in rows if r["method"] == name])
        d = np.array([r["distinct"] for r in rows if r["method"] == name])
        order = np.argsort(-d)
        wrong = np.cumsum(e[order] > 25) / np.arange(1, len(e) + 1)
        good = np.flatnonzero(wrong <= 0.01)
        keep = order[: good[-1] + 1] if len(good) else order[:0]
        out.append({
            "method": name, "n": len(e), "median_m": float(np.median(e)),
            "within_10m": float(np.mean(e <= 10)), "within_25m": float(np.mean(e <= 25)),
            "kept": len(keep) / len(e), "kept_p95_m": float(np.percentile(e[keep], 95)) if len(keep) else None,
            "distinct_cut": float(d[keep].min()) if len(keep) else None,
        })
    return out


def show(summary: list[dict]) -> None:
    print(f"{'method':<14} {'n':>5} {'median':>8} {'<=10 m':>7} {'<=25 m':>7} {'kept':>7} {'p95 kept':>9}")
    for s in summary:
        p95 = "-" if s["kept_p95_m"] is None else f"{s['kept_p95_m']:.1f} m"
        print(f"{s['method']:<14} {s['n']:>5} {s['median_m']:>6.1f} m {s['within_10m']:>7.1%} {s['within_25m']:>7.1%} {s['kept']:>7.1%} {p95:>9}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("queries", type=Path)
    ap.add_argument("satellite", type=Path)
    ap.add_argument("--search", type=int, default=128, help="prior is wrong by up to this many metres, each axis")
    ap.add_argument("--count", type=int, default=1000, help="queries, evenly spaced through the file")
    ap.add_argument("--methods", nargs="+", choices=METHODS, default=list(METHODS))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    args = (a.queries, a.satellite, a.search)
    _open(*args)
    picks = np.unique(np.linspace(0, len(_pairs) - 1, min(a.count, len(_pairs))).astype(int))
    if a.jobs == 1:
        rows = [r for i in picks for r in _score((int(i), a.methods))]
    else:
        with ProcessPoolExecutor(a.jobs, initializer=_open, initargs=args) as pool:
            rows = [r for rs in pool.map(_score, [(int(i), a.methods) for i in picks], chunksize=8) for r in rs]
    summary = summarise(rows)
    show(summary)
    if a.json:
        a.json.write_text(json.dumps({"search_m": a.search, "queries": a.queries.name, "summary": summary, "rows": rows}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
