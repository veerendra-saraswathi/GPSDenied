"""Procedural terrain and night-time thermal scenes, so the pipeline runs without hardware.

Three rasters on one grid:
- `dem`: rolling terrain, a few tens of metres of relief.
- `reference`: the georeferenced night thermal map the estimator matches against, as a
  survey flight or a map product would provide it.
- `world`: the scene on the night of the flight. It is the reference with a different
  contrast and offset, a slow temperature field, and fields that changed since the survey,
  so matching is never against an identical copy.

Night cues the reference models: lower ground pools cold air; water stays warmer than
land; roads and buildings release the day's heat; fields differ by crop and moisture.
"""

from __future__ import annotations

import numpy as np

from .correlate import box_blur
from .maps import GeoGrid


def _smoothstep(x):
    return x * x * (3 - 2 * x)


def value_noise(shape, cell_px: float, rng: np.random.Generator) -> np.ndarray:
    """Unit-variance-ish smooth noise with features about cell_px across."""
    gh = int(np.ceil(shape[0] / cell_px)) + 2
    gw = int(np.ceil(shape[1] / cell_px)) + 2
    g = rng.standard_normal((gh, gw)).astype(np.float32)
    y = np.arange(shape[0]) / cell_px
    x = np.arange(shape[1]) / cell_px
    y0 = y.astype(np.int64)
    x0 = x.astype(np.int64)
    ty = _smoothstep(y - y0).astype(np.float32)[:, None]
    tx = _smoothstep(x - x0).astype(np.float32)[None, :]
    rows = g[y0, :] * (1 - ty) + g[y0 + 1, :] * ty
    return rows[:, x0] * (1 - tx) + rows[:, x0 + 1] * tx


def fractal(shape, gsd_m, scales_m, amps, rng) -> np.ndarray:
    out = np.zeros(shape, np.float32)
    for s, a in zip(scales_m, amps):
        out += a * value_noise(shape, max(s / gsd_m, 1.0), rng)
    return out


def patchwork(shape, cell_px: float, rng, sigma: float) -> np.ndarray:
    """Voronoi cells, each one value: a field pattern."""
    gh = int(shape[0] / cell_px) + 3
    gw = int(shape[1] / cell_px) + 3
    jit = rng.random((gh, gw, 2)).astype(np.float32)
    vals = rng.normal(0.0, sigma, (gh, gw)).astype(np.float32)
    yy = (np.arange(shape[0]) / cell_px).astype(np.float32)
    xx = (np.arange(shape[1]) / cell_px).astype(np.float32)
    iy = yy.astype(np.int64) + 1
    ix = xx.astype(np.int64) + 1
    best = np.full(shape, np.inf, np.float32)
    out = np.zeros(shape, np.float32)
    for dy in (-1, 0, 1):
        cy = iy + dy
        for dx in (-1, 0, 1):
            cx = ix + dx
            sy = (cy - 1)[:, None] + jit[cy[:, None], cx[None, :], 0]
            sx = (cx - 1)[None, :] + jit[cy[:, None], cx[None, :], 1]
            d = (sy - yy[:, None]) ** 2 + (sx - xx[None, :]) ** 2
            closer = d < best
            best = np.where(closer, d, best)
            out = np.where(closer, vals[cy[:, None], cx[None, :]], out)
    return out


def _segment(img, r0, c0, r1, c1, width_px, amp):
    rmin, rmax = int(max(min(r0, r1) - 3 * width_px, 0)), int(min(max(r0, r1) + 3 * width_px, img.shape[0] - 1))
    cmin, cmax = int(max(min(c0, c1) - 3 * width_px, 0)), int(min(max(c0, c1) + 3 * width_px, img.shape[1] - 1))
    if rmax <= rmin or cmax <= cmin:
        return
    rr, cc = np.mgrid[rmin : rmax + 1, cmin : cmax + 1].astype(np.float32)
    vr, vc = r1 - r0, c1 - c0
    L2 = vr * vr + vc * vc + 1e-9
    u = np.clip(((rr - r0) * vr + (cc - c0) * vc) / L2, 0, 1)
    d2 = (rr - r0 - u * vr) ** 2 + (cc - c0 - u * vc) ** 2
    img[rmin : rmax + 1, cmin : cmax + 1] += amp * np.exp(-d2 / (2 * width_px**2))


def make_scene(size_m: float, gsd_m: float, seed: int, base_alt_m: float = 300.0, difference_k: float = 0.5):
    """(dem, reference, world) GeoGrids covering a size_m square centred on the origin.

    `difference_k` is the strength (kelvin, 1 sigma per octave) of detail that is in tonight's
    scene but not in the map: the main unknown until there is field data."""
    rng = np.random.default_rng(seed)
    n = round(size_m / gsd_m) + 1
    shape = (n, n)
    half = (n - 1) / 2 * gsd_m
    grid = {"gsd_m": gsd_m, "east0_m": -half, "north0_m": half}

    dem = base_alt_m + fractal(shape, gsd_m, [6000, 2500, 1000, 400, 150, 60], [40, 25, 12, 6, 2.5, 1.0], rng)

    temp = 281.0 + fractal(shape, gsd_m, [2000, 600, 200, 80, 30, 12], [1.0, 0.8, 0.8, 0.6, 0.5, 0.3], rng)
    farmland = value_noise(shape, 1500 / gsd_m, rng) > -0.4
    temp += np.where(farmland, patchwork(shape, 120 / gsd_m, rng, 1.2), 0.0)
    temp += 0.05 * (dem - box_blur(dem, max(1, int(300 / gsd_m))))  # cold air pools in hollows
    for _ in range(int(size_m / 250)):  # roads: warm asphalt lines
        r0, c0, r1, c1 = rng.uniform(0, n, 4)
        _segment(temp, r0, c0, r1, c1, width_px=max(0.8, 6 / gsd_m), amp=2.5)
    for _ in range(max(1, int((size_m / 3000) ** 2 * 3))):  # settlements: clusters of warm roofs
        cr, cc = rng.uniform(0.05 * n, 0.95 * n, 2)
        for _ in range(60):
            r = int(cr + rng.normal(0, 25)) % n
            c = int(cc + rng.normal(0, 25)) % n
            h, w = rng.integers(2, 5, 2)
            temp[r : r + h, c : c + w] += rng.uniform(3, 6)
    water = dem < np.percentile(dem, 5)  # lakes in the lowest ground stay warm and uniform
    temp = np.where(water, 284.0 + 0.1 * value_noise(shape, 40 / gsd_m, rng), temp)

    gain = rng.uniform(0.8, 1.2)
    world = temp.mean() + gain * (temp - temp.mean()) + rng.normal(0, 1.0)
    world += 0.6 * value_noise(shape, 1500 / gsd_m, rng)
    changed = patchwork(shape, 150 / gsd_m, rng, 1.0)
    world += np.where(np.abs(changed) > 1.6, changed, 0.0)  # ~10% of fields look different tonight

    world += difference_k * fractal(shape, gsd_m, [200, 80, 30, 12], [1.0, 1.0, 1.0, 0.5], rng)

    return (
        GeoGrid(dem.astype(np.float32), **grid),
        GeoGrid(temp.astype(np.float32), **grid),
        GeoGrid(world.astype(np.float32), **grid),
    )
