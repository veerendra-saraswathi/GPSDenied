"""Stage 1, on the bench: are the sensors on one clock, and how is the camera turned against the motion sensor?

  python -m gpsdenied.bench lens first.gdrec --focal-px 408 --save lens.json
  python -m gpsdenied.bench check first.gdrec --lens lens.json --save delays.json
  python -m gpsdenied.bench check second.gdrec --lens lens.json --against delays.json
  python -m gpsdenied.bench simulate first.gdrec

The rig stands still for ten seconds, then is turned by hand about all three axes. Every sensor sees the same turning,
the camera as moving pictures, the altimeter as a changing distance to a wall, the RTK antenna as an arc, so each
one's delay against the motion sensor is the shift in time that makes them agree. How to do it: docs/bench.md.
The second recording, made after switching everything off and on, shows whether the delays stay put.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from .camera import COUNTS_AT_280K, COUNTS_PER_K, Camera, rot_exp, rot_log, rot_zyx
from .geo import LocalFrame
from .lens import LENS_MARK_DEG, Lens, Straightener, calibrate
from .maps import bilinear
from .recording import ALTIMETER, BARO, FRAME, IMU, NAMES, RTK, RTK_FIXED, Recorder, Recording

CLOCK_MARK_S, ANGLE_MARK_DEG = 0.005, 0.1  # set beforehand in docs/night-flight-plan.md
STILL_S = 8.0  # at rest at the start, for the gyro's offset
MAX_DELAY_S = 0.4
STRAIGHT_DEG = 70.0  # view angle of the straight picture made from a wide lens's
BLOCKS = 6  # each delay is worked out again on six parts of the recording; their spread is its uncertainty
T_95 = 2.571 / np.sqrt(BLOCKS)  # 95 % of a mean of six (Student's t, 5 degrees of freedom)


# --- one clock ---------------------------------------------------------------------------------------------------

def common_times(host: np.ndarray, sensor: np.ndarray, day_s: float = 0.0) -> tuple[np.ndarray, dict]:
    """A sensor's samples on the computer's clock, without the jitter of their arrival.

    A sample can arrive late but never early, so the line under all the points (computer time minus sensor time) is the
    sensor's clock plus the shortest time a sample takes to arrive. That shortest time cannot be seen from here; the
    turning rig shows it. Without a sensor time the arrival is all there is."""
    if np.isnan(sensor).any():
        return host, {"own_clock": False}
    if day_s:  # a receiver's time of day starts again at midnight
        sensor = sensor + day_s * np.cumsum(np.concatenate([[0], np.diff(sensor) < -day_s / 2]))
    if (np.diff(sensor) <= 0).any():
        raise ValueError("a sensor's own clock ran backwards or stood still: it was reset, or repeats samples")
    x, y = sensor - sensor[0], host - sensor
    y0 = y[0]
    y = y - y0
    hull: list[int] = []  # lower convex hull
    for k in range(len(x)):
        while len(hull) > 1 and ((x[hull[-1]] - x[hull[-2]]) * (y[k] - y[hull[-2]])
                                 <= (y[hull[-1]] - y[hull[-2]]) * (x[k] - x[hull[-2]])):
            hull.pop()
        hull.append(k)
    # Of all lines under the points, the one closest to them on average runs along the hull below their mean.
    j = int(np.clip(np.searchsorted(x[hull], x.mean()), 1, len(hull) - 1))
    a, b = hull[j - 1], hull[j]
    drift = (y[b] - y[a]) / (x[b] - x[a])
    line = y[a] + drift * (x - x[a])
    wait = y - line
    parts = [w.min() for w in np.array_split(wait, max(1, min(20, len(x) // 50)))]
    return sensor + y0 + line, {"own_clock": True, "drift_ppm": float(drift * 1e6),
                                "jitter_p99_ms": float(np.percentile(wait, 99) * 1e3), "bend_ms": float(max(parts) * 1e3)}


def health(t: np.ndarray) -> dict:
    step = np.diff(t)
    typical = float(np.median(step))
    return {"samples": len(t), "rate_hz": 1 / typical, "missing": int(np.sum(np.maximum(np.round(step / typical) - 1, 0))),
            "longest_gap_s": float(step.max())}


# --- turning, from the gyro and from the pictures ------------------------------------------------------------------

def exp_many(v: np.ndarray) -> np.ndarray:
    """Rotation matrices of many rotation vectors."""
    a = np.sqrt((v**2).sum(1))[:, None, None]
    K = np.zeros((len(v), 3, 3))
    K[:, 0, 1], K[:, 0, 2], K[:, 1, 2] = -v[:, 2], v[:, 1], -v[:, 0]
    K -= K.transpose(0, 2, 1)
    return np.eye(3) + np.sinc(a / np.pi) * K + 0.5 * np.sinc(a / (2 * np.pi)) ** 2 * (K @ K)


class Turning:
    """The rig's attitude at any time, against its attitude at the start, from the gyro."""

    def __init__(self, t: np.ndarray, gyro: np.ndarray):
        still = t < t[0] + STILL_S
        self.moved_dps = float(np.degrees(gyro[still].std(0).max()))
        self.t, self.rate = t, gyro - gyro[still].mean(0)
        self.R = np.empty((len(t), 3, 3))
        self.R[0] = np.eye(3)
        for k, step in enumerate(exp_many(self.rate[1:] * np.diff(t)[:, None])):
            self.R[k + 1] = self.R[k] @ step

    def at(self, t: np.ndarray) -> np.ndarray:
        k = np.clip(np.searchsorted(self.t, t, "right") - 1, 0, len(self.t) - 2)
        return self.R[k] @ exp_many(self.rate[k + 1] * (t - self.t[k])[:, None])


def turn_between(camera: Camera, a: np.ndarray, b: np.ndarray, guess: np.ndarray, every: int = 2) -> tuple[np.ndarray, float]:
    """How the camera turned from picture a to picture b, as a rotation vector in its own axes, and the part of the
    picture's contrast left unexplained. Right only for turning on the spot in front of something distant.
    Every second row and column of a is enough: four numbers are sought, and there are thousands of pixels."""
    rays = camera.rays_body()[::every, ::every].reshape(-1, 3)

    def look(v):
        d = rays @ rot_exp(v)  # each ray of a, in the axes of b
        z = -d[:, 2]
        return bilinear(b, camera.c_px - camera.f_px * d[:, 0] / z, camera.c_px - camera.f_px * d[:, 1] / z)

    v, step, flat, left = guess.copy(), 1e-3, a[::every, ::every].ravel(), np.inf
    for _ in range(12):
        now = look(v)
        J = np.column_stack([(look(v + step * e) - look(v - step * e)) / (2 * step) for e in np.eye(3)] + [np.ones(len(now))])
        ok = np.isfinite(now) & np.isfinite(J).all(1)
        if ok.sum() < 0.3 * len(flat):
            return v, np.inf
        r = flat[ok] - now[ok]
        d = np.linalg.lstsq(J[ok], r, rcond=None)[0]  # the last one is a change of level of the whole picture
        v += d[:3]
        left = float((r - J[ok] @ d).std() / max(flat[ok].std(), 1e-9))
        if np.abs(d[:3]).max() < 1e-5:  # a two-thousandth of a degree
            break
    return v, left


def shrink(counts: np.ndarray, to: int = 96) -> np.ndarray:
    """The middle square, averaged down to about `to` pixels."""
    rows, cols = counts.shape
    n = max(1, min(rows, cols) // to)
    side = min(rows, cols) // n * n
    r, c = (rows - side) // 2, (cols - side) // 2
    return counts[r : r + side, c : c + side].reshape(side // n, n, side // n, n).mean((1, 3))


def _best(cost) -> float:
    """The delay of least cost: a coarse search, then narrower ones around the best."""
    centre, span, step = 0.0, MAX_DELAY_S, 0.01
    while step > 2e-5:
        grid = centre + np.arange(-round(span / step), round(span / step) + 1) * step
        centre = float(grid[int(np.argmin([cost(d) for d in grid]))])
        span, step = 1.5 * step, step / 5
    return centre


def _spread(parts: np.ndarray) -> np.ndarray:
    return T_95 * parts.std(0, ddof=1)


def camera_check(turning: Turning, t: np.ndarray, frames: list, hfov_deg: float) -> dict:
    """Delay of the camera, and the rotation that takes the motion sensor's axes to the camera's."""
    small = [shrink(np.asarray(f)) / COUNTS_PER_K for f in frames]
    camera = Camera(small[0].shape[0], hfov_deg)
    inside = (t[:-1] > turning.t[0] + STILL_S) & (t[1:] + MAX_DELAY_S < turning.t[-1])
    pairs = np.flatnonzero(inside & (np.diff(t) < 1.5 * np.median(np.diff(t))))
    seen, left, last = np.zeros((len(pairs), 3)), np.zeros(len(pairs)), np.zeros(3)
    for i, k in enumerate(pairs):
        seen[i], left[i] = turn_between(camera, small[k], small[k + 1], last)
        if left[i] >= 0.3 and last.any():
            seen[i], left[i] = turn_between(camera, small[k], small[k + 1], np.zeros(3))
        last = seen[i] if left[i] < 0.3 else np.zeros(3)
    use = np.flatnonzero(left < 0.3)  # not a blank picture
    if len(use) < 100:
        raise ValueError("the pictures do not follow the turning: too few, too little contrast, or something close by in view")

    def fit(delay, i):
        A, B = turning.at(t[pairs[i]] - delay), turning.at(t[pairs[i] + 1] - delay)
        g = np.array([rot_log(x) for x in A.transpose(0, 2, 1) @ B])
        U, _, Vt = np.linalg.svd(seen[i].T @ g)  # Kabsch: the rotation that best takes one set of turns to the other
        M = U @ np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))]) @ Vt
        return M, g @ M.T

    def solve(i):
        delay = _best(lambda d: float(np.abs(seen[i] - fit(d, i)[1]).sum()))
        return delay, *fit(delay, i)

    for _ in range(2):  # leave out what fits far worse than the rest, such as pictures repeated by a closed shutter
        miss = np.linalg.norm(seen[use] - solve(use)[2], axis=1)
        use = use[miss < 5 * np.median(miss) + 1e-6]
    delay, M, turned = solve(use)
    parts = [solve(p) for p in np.array_split(use, BLOCKS)]
    across = turned[:, :2]  # turning across the view, not about its centre: its size depends on the lens
    return {"delay_s": delay, "delay_95_s": float(_spread(np.array([p[0] for p in parts]))),
            "angle_deg": np.degrees(rot_log(M)).tolist(),
            "angle_95_deg": float(np.degrees(_spread(np.array([rot_log(p[1] @ M.T) for p in parts]))).max()),
            "lens_ratio": float((across * seen[use][:, :2]).sum() / (across**2).sum()),
            "pictures_used": len(use), "pictures_tried": len(pairs)}


def arc_check(turning: Turning, t: np.ndarray, y: np.ndarray) -> dict:
    """Delay of any reading that is a fixed linear function of the rig's attitude: the antenna's position on its arm,
    or one over the altimeter's distance to a flat wall. Nothing need be known about the arm or the wall."""
    y = y.reshape(len(t), -1)
    ok = np.isfinite(y).all(1) & (t > turning.t[0] + STILL_S) & (t + MAX_DELAY_S < turning.t[-1])
    t, y = t[ok], y[ok]
    if len(t) < 20 * BLOCKS:
        raise ValueError(f"only {len(t)} usable readings, {20 * BLOCKS} are needed")

    def misfit(d, i):
        X = np.column_stack([np.ones(len(i)), turning.at(t[i] - d).reshape(-1, 9)])
        return y[i] - X @ np.linalg.lstsq(X, y[i], rcond=1e-9)[0]

    def solve(i):
        return _best(lambda d: float((misfit(d, i) ** 2).sum()))

    use = np.arange(len(t))
    for _ in range(2):
        miss = np.linalg.norm(misfit(solve(use), use), axis=1)
        use = use[miss < 5 * np.median(miss) + 1e-12]
    delay = solve(use)
    explained = 1 - (misfit(delay, use) ** 2).sum() / ((y[use] - y[use].mean(0)) ** 2).sum()
    return {"delay_s": delay, "delay_95_s": float(_spread(np.array([solve(p) for p in np.array_split(use, BLOCKS)]))),
            "explained": float(explained), "readings_used": len(use)}


# --- the whole check ---------------------------------------------------------------------------------------------

def find_lens(rec: Recording, focal_px: float, most: int = 240) -> tuple[Lens, dict]:
    for kind in (IMU, FRAME):
        if len(rec.host.get(kind, ())) < 2:
            raise ValueError(f"{NAMES[kind]}: nothing recorded")
    t, t_imu = (common_times(rec.host[k], rec.sensor[k])[0] for k in (FRAME, IMU))
    frames = rec.values[FRAME]
    turning = Turning(t_imu, rec.values[IMU][:, 3:6])
    return calibrate(turning, t, frames, Lens.guess(*frames[0].shape, focal_px), STILL_S, MAX_DELAY_S, most)


def check(rec: Recording, hfov_deg: float, lens: Lens | None = None) -> dict:
    """`hfov_deg` is the view angle of the picture's middle square, or with a `lens` that of the straight picture made from it."""
    out: dict = {"damaged_bytes": rec.damaged_bytes, "streams": {}, "delays": {}, "problems": []}
    times = {}
    for kind in (IMU, FRAME, ALTIMETER, RTK, BARO):
        name = NAMES[kind]
        if len(rec.host.get(kind, ())) < 2:
            out["problems"].append(f"{name}: nothing recorded")
            continue
        try:
            times[kind], clock = common_times(rec.host[kind], rec.sensor[kind], 86400.0 if kind == RTK else 0.0)
        except ValueError as e:
            out["problems"].append(f"{name}: {e}")
            continue
        out["streams"][name] = {**health(times[kind]), **clock}
        if clock.get("bend_ms", 0) > CLOCK_MARK_S * 1e3 / 2:
            out["problems"].append(f"{name}: its clock does not run evenly, {clock['bend_ms']:.1f} ms off a straight line")
    if IMU not in times:
        return out
    turning = Turning(times[IMU], rec.values[IMU][:, 3:6])
    if turning.moved_dps > 0.5:
        out["problems"].append(f"the rig was not still for the first {STILL_S:.0f} s")
    for kind in (FRAME, ALTIMETER, RTK):
        if kind not in times:
            continue
        try:
            t, v = times[kind], rec.values[kind]
            if kind == FRAME:
                if lens is not None:
                    v = [*map(Straightener(lens, Camera(96, hfov_deg)), v)]
                found = camera_check(turning, t, v, hfov_deg)
            elif kind == ALTIMETER:
                found = arc_check(turning, t, 1 / np.where(v[:, 0] > 0, v[:, 0], np.nan))
            else:
                fixed = v[:, 3] == RTK_FIXED
                out["streams"][NAMES[RTK]]["fixed"] = float(fixed.mean())
                if not fixed.any():
                    raise ValueError("no fixed RTK position")
                frame = LocalFrame(*v[fixed][0, :3])
                found = arc_check(turning, t[fixed], np.column_stack(frame.to_local(*v[fixed][:, :3].T)))
            if found.get("explained", 1.0) < 0.9:
                raise ValueError(f"the turning explains only {found['explained']:.0%} of its readings")
            out["delays"][NAMES[kind]] = found
        except ValueError as e:
            out["problems"].append(f"{NAMES[kind]}: {e}")
    return out


def judge(now: dict, before: dict | None) -> list[tuple[str, bool, str]]:
    """One line for each mark. A delay may be large, since it is corrected; it has to be known, and to stay the same."""
    lines = []
    for name in (NAMES[FRAME], NAMES[ALTIMETER], NAMES[RTK]):
        d = now["delays"].get(name)
        if d is None:
            lines.append((f"{name} clock", False, "not measured"))
            continue
        ok, text = d["delay_95_s"] <= CLOCK_MARK_S, f"delay {d['delay_s'] * 1e3:+.1f} ms, known to {d['delay_95_s'] * 1e3:.1f} ms"
        if before is not None:
            old = before["delays"].get(name)
            moved = abs(d["delay_s"] - old["delay_s"]) if old else np.inf
            ok, text = ok and moved <= CLOCK_MARK_S, f"{text}, moved {moved * 1e3:.1f} ms"
        lines.append((f"{name} clock", bool(ok), text))
    d = now["delays"].get(NAMES[FRAME])
    if d is not None:
        ok = d["angle_95_deg"] <= ANGLE_MARK_DEG
        text = "about x, y, z {:+.2f} {:+.2f} {:+.2f} deg".format(*d["angle_deg"]) + f", known to {d['angle_95_deg']:.2f}"
        old = before and before["delays"].get(NAMES[FRAME])
        if old:
            moved = np.degrees(np.linalg.norm(rot_log(rot_exp(np.radians(d["angle_deg"])) @ rot_exp(np.radians(old["angle_deg"])).T)))
            ok, text = ok and moved <= ANGLE_MARK_DEG, f"{text}, moved {moved:.2f}"
        lines.append(("camera angle", bool(ok), text))
        lines.append(("lens angle", abs(d["lens_ratio"] - 1) < 0.01, f"picture moves {d['lens_ratio']:.3f} times what --hfov says"))
    return lines


# The 95 x 77 degree lens of docs/sensor-choice.md at a quarter of its pixels, with its axis off centre.
WIDE = Lens(128, 160, 102.0, 64.3, 78.6, (-0.055, -0.025, 0.008))


# --- a made-up bench -----------------------------------------------------------------------------------------------

def simulate(path: Path, seed: int = 1, duration_s: float = 90.0, delays_s: dict[bytes, float] | None = None,
             angle_deg=(0.8, -0.5, 1.2), hfov_deg: float = 60.0, lens: Lens | None = None) -> dict:
    """A recording with known delays, clocks that drift, late arrivals, a shutter, and a turned camera.
    Returns the true delays against the motion sensor."""
    rng = np.random.default_rng(seed)
    delays_s = {IMU: 0.003, FRAME: 0.062, ALTIMETER: 0.021, RTK: 0.085, BARO: 0.03} | (delays_s or {})
    freq, phase = rng.uniform(0.25, 0.6, (3, 2)), rng.uniform(0, 6.28, (3, 2))

    def pose(t: float) -> np.ndarray:
        on = min(max((t - STILL_S - 2) / 3, 0.0), 1.0)
        return rot_zyx(*(on * np.radians([9.0, 9.0, 11.0]) * np.sin(2 * np.pi * freq * t + phase).sum(1)))

    M = rot_exp(np.radians(angle_deg))  # motion sensor's axes to the camera's
    rays = Camera(96, hfov_deg).rays_body().reshape(-1, 3)
    rays /= np.linalg.norm(rays, axis=1)[:, None]
    size_px = (96, 96)
    if lens is not None:
        size_px = (lens.rows, lens.cols)
        rays = lens.rays(*(x.ravel().astype(float) for x in np.indices(size_px)))
    waves, turns, size = rng.normal(0, 14, (3, 40)), rng.uniform(0, 6.28, 40), rng.exponential(0.5, 40)
    samples = []  # (arrival, kind, sensor time, values)
    latest: dict[bytes, float] = {}

    def add(kind, t, values, clock_off, drift_ppm, late_s):
        latest[kind] = max(latest.get(kind, 0.0) + 1e-6, t + delays_s[kind] + rng.exponential(late_s))  # none overtakes another
        samples.append((latest[kind], kind, (t + clock_off) * (1 + drift_ppm * 1e-6), values))

    nan = float("nan")
    offset = np.radians(rng.normal(0, 0.05, 3))
    dt, before = 1 / 200, pose(0.0)
    for k in range(1, round(duration_s / dt)):
        R = pose(k * dt)
        gyro = rot_log(before.T @ R) / dt + offset + np.radians(rng.normal(0, 0.05, 3))
        add(IMU, k * dt, [*(R.T @ (0, 0, 9.80665) + rng.normal(0, 0.05, 3)), *gyro, 0, 0, 0], 1000.0, 30, 0.0005)
        before = R
    fixed_pattern, shown = rng.normal(0, 0.05, size_px), None
    for k in range(1, int(duration_s * 9)):
        t = k / 9 + 0.001
        if k % 270 > 2 or shown is None:  # otherwise the shutter is closed and the last picture is repeated
            temp = 285 + np.cos((rays @ (pose(t) @ M.T).T) @ waves + turns) @ size
            temp = temp.reshape(size_px) + fixed_pattern + rng.normal(0, 0.05, size_px)
            shown = np.round(COUNTS_AT_280K + COUNTS_PER_K * (temp - 280)).astype(np.uint16)
        add(FRAME, t, shown, -50.0, -40, 0.002)
    wall, beam = np.array([0.1, 0.05, -1.0]), np.array([0.01, 0.02, -1.0])
    for k in range(1, int(duration_s * 20)):
        t = k / 20 + 0.007
        r = 25.0 / (wall @ (pose(t) @ beam)) + rng.normal(0, 0.05)
        add(ALTIMETER, t, [r if rng.random() > 0.02 else nan], nan, 0, 0.0004)
        add(BARO, k / 20, [500 + rng.normal(0, 0.3)], nan, 0, 0.001)
    here, arm = LocalFrame(17.0, 78.0, 500.0), np.array([0.1, 0.3, 0.95])
    for k in range(1, int(duration_s * 10)):
        p = pose(k / 10) @ arm + rng.normal(0, 0.008, 3)
        quality = RTK_FIXED if rng.random() > 0.03 else 5
        add(RTK, k / 10, [*map(float, here.to_geodetic(*p)), quality], 86400.0 - 30, 0, 0.004)  # midnight after 30 s
    samples.sort(key=lambda s: s[0])
    with Recorder(path, waiting=len(samples) + 1) as rec:
        for arrival, kind, t_sensor, values in samples:
            rec.write(kind, values, t_sensor % 86400.0 if kind == RTK else t_sensor, round((arrival + 5000) * 1e9))
    return {NAMES[k]: d - delays_s[IMU] for k, d in delays_s.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("file", type=Path)
    p.add_argument("--hfov", type=float, help="view angle of the middle square of a picture that is straight already, degrees")
    p.add_argument("--lens", type=Path, help="lens found from the first recording, for a camera that bends the picture")
    p.add_argument("--save", type=Path)
    p.add_argument("--against", type=Path, help="delays saved from an earlier recording")
    p = sub.add_parser("lens")
    p.add_argument("file", type=Path)
    p.add_argument("--focal-px", type=float, required=True, help="focal length over pixel size, such as 4.9 mm / 12 um = 408")
    p.add_argument("--save", type=Path, required=True)
    p = sub.add_parser("simulate")
    p.add_argument("--wide", action="store_true", help="a 95 degree lens that bends the picture, 160 x 128 pixels: --focal-px 102")
    p.add_argument("file", type=Path)
    p.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    if a.cmd == "simulate":
        truth = simulate(a.file, a.seed, lens=WIDE if a.wide else None)
        print("true delays, ms:", {k: round(v * 1e3, 1) for k, v in truth.items()}, " true angle, deg: 0.8 -0.5 1.2")
        return 0
    if a.cmd == "lens":
        lens, how = find_lens(Recording(a.file), a.focal_px)
        lens.save(a.save, **how)
        ok = how["halves_apart_deg"] <= LENS_MARK_DEG
        print(f"focal length {lens.f:.1f} px, centre {lens.row0:.1f} {lens.col0:.1f}, bend {' '.join(f'{k:+.4f}' for k in lens.k)}")
        print(f"{how['pairs_used']} pairs of pictures, {how['unexplained']:.0%} of their contrast unexplained")
        print(f"{'PASS' if ok else 'FAIL'}  lens  the two halves of the recording agree to {how['halves_apart_deg']:.3f} deg")
        return 0 if ok else 1
    if (a.hfov is None) == (a.lens is None):
        ap.error("give either --lens or --hfov")
    r = check(Recording(a.file), a.hfov or STRAIGHT_DEG, a.lens and Lens.load(a.lens))
    print("sensor           samples     Hz  missing  longest gap   late 99 %   clock drift")
    for name, s in r["streams"].items():
        own = f"{s['jitter_p99_ms']:8.1f} ms  {s['drift_ppm']:+8.1f} ppm" if s["own_clock"] else "   no clock of its own"
        print(f"{name:<15} {s['samples']:>8} {s['rate_hz']:>6.1f} {s['missing']:>8} {s['longest_gap_s']:>10.3f} s {own}")
    if r["damaged_bytes"]:
        print(f"{r['damaged_bytes']} damaged bytes were skipped")
    for problem in r["problems"]:
        print("PROBLEM ", problem)
    lines = judge(r, json.loads(a.against.read_text()) if a.against else None)
    for name, ok, text in lines:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<16} {text}")
    if a.save:
        a.save.write_text(json.dumps(r, indent=1) + "\n")
    good = bool(lines) and all(ok for _, ok, _ in lines) and not r["problems"]
    print(("PASS" if a.against else "GOOD SO FAR: now switch everything off and on, and record again") if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
