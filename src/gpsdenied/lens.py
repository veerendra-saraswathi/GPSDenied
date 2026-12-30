"""A wide lens that bends the picture: its model, its calibration, and pictures made straight.

A straight (pinhole) lens puts a ray at angle a from the axis at f tan(a) from the picture's centre. A wide one puts it
near f a instead, here f (a + k1 a^3 + k2 a^5 + k3 a^7). For the 95 degree lens that is up to 56 % off (docs/sensor-choice.md).
Everything else in this project assumes a straight lens, so pictures are straightened once, as they come in.

`calibrate` needs no test chart: in the bench recording the gyro says how far the rig turned, and so where each point of one
picture must appear in the next. The lens for which they agree is the right one.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .camera import Camera, rot_exp

LENS_MARK_DEG = 0.1  # as for the camera's angle: docs/night-flight-plan.md


@dataclass(frozen=True)
class Lens:
    rows: int
    cols: int
    f: float  # pixels, on the axis: focal length over pixel size
    row0: float  # where the axis meets the picture
    col0: float
    k: tuple[float, ...] = (0.0, 0.0, 0.0)

    @classmethod
    def guess(cls, rows: int, cols: int, f: float) -> Lens:
        return cls(rows, cols, f, (rows - 1) / 2, (cols - 1) / 2)

    def _bend(self, a):
        """Distance from the centre over f, and its slope, at angle a from the axis."""
        r, slope = np.array(a, float), np.ones_like(a, float)
        for n, k in enumerate(self.k):
            r, slope = r + k * a ** (2 * n + 3), slope + (2 * n + 3) * k * a ** (2 * n + 2)
        return r, slope

    def project(self, d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Row and column of rays (..., 3) in the camera's axes: x to the front, y to the left, z up, looking along -z."""
        across = np.hypot(d[..., 0], d[..., 1])
        r = self.f * self._bend(np.arctan2(across, -d[..., 2]))[0]
        s = np.where(across > 1e-9, r / np.maximum(across, 1e-9), self.f)
        return self.row0 - s * d[..., 0], self.col0 - s * d[..., 1]

    def rays(self, row: np.ndarray, col: np.ndarray) -> np.ndarray:
        """Unit rays of picture points: the inverse of `project`."""
        x, y = (self.row0 - row) / self.f, (self.col0 - col) / self.f
        r = np.hypot(x, y)
        a = r.copy()
        for _ in range(12):
            got, slope = self._bend(a)
            a = np.clip(a - (got - r) / np.maximum(slope, 0.1), 0, 1.5)
        s = np.where(r > 1e-12, np.sin(a) / np.maximum(r, 1e-12), 1.0)
        return np.stack([s * x, s * y, -np.cos(a)], -1)

    def save(self, path: Path, **more) -> None:
        path.write_text(json.dumps(asdict(self) | more, indent=1) + "\n")

    @classmethod
    def load(cls, path: Path) -> Lens:
        d = json.loads(path.read_text())
        return cls(d["rows"], d["cols"], d["f"], d["row0"], d["col0"], tuple(d["k"]))


class Straightener:
    """Turns the camera's pictures into those a straight lens would give. Where each pixel comes from is worked out once."""

    def __init__(self, lens: Lens, camera: Camera):
        fine = max(1, round(lens.f / camera.f_px))  # several points to a new pixel, so that detail is averaged, not skipped
        many = Camera(camera.n_px * fine, camera.hfov_deg)
        row, col = lens.project(many.rays_body())
        if row.min() < 0 or col.min() < 0 or row.max() > lens.rows - 1 or col.max() > lens.cols - 1:
            raise ValueError(f"the lens does not see the whole of a {camera.hfov_deg:g} degree square")
        r0, c0 = np.minimum(row.astype(int), lens.rows - 2), np.minimum(col.astype(int), lens.cols - 2)
        self.shape, self.n, self.fine = (lens.rows, lens.cols), camera.n_px, fine
        self.at = r0 * lens.cols + c0
        self.down, self.right = (row - r0).astype(np.float32), (col - c0).astype(np.float32)

    def __call__(self, counts: np.ndarray) -> np.ndarray:
        if counts.shape != self.shape:
            raise ValueError(f"the lens was calibrated on {self.shape} pictures, not {counts.shape}")
        p, at, c = np.asarray(counts, np.float32).ravel(), self.at, self.shape[1]
        top = p[at] + self.right * (p[at + 1] - p[at])
        low = p[at + c] + self.right * (p[at + c + 1] - p[at + c])
        out = (top + self.down * (low - top)).reshape(self.n, self.fine, self.n, self.fine).mean((1, 3))
        return np.round(out).astype(np.uint16)


# --- calibration ---------------------------------------------------------------------------------------------------

def _blocks(p: np.ndarray, n: int) -> np.ndarray:
    r, c = p.shape[-2] // n, p.shape[-1] // n
    return p[..., : r * n, : c * n].reshape(*p.shape[:-2], r, n, c, n).mean((-3, -1))


def _sample(stack: np.ndarray, row: np.ndarray, col: np.ndarray) -> np.ndarray:
    """Picture i of the stack at the points of line i; NaN outside."""
    rows, cols = stack.shape[1:]
    inside = (row >= 0) & (col >= 0) & (row <= rows - 1) & (col <= cols - 1)
    row, col = np.where(inside, row, 0), np.where(inside, col, 0)
    r, c = np.minimum(row.astype(int), rows - 2), np.minimum(col.astype(int), cols - 2)
    i, dr, dc = np.arange(len(stack))[:, None], row - r, col - c
    v = ((1 - dr) * ((1 - dc) * stack[i, r, c] + dc * stack[i, r, c + 1])
         + dr * ((1 - dc) * stack[i, r + 1, c] + dc * stack[i, r + 1, c + 1]))
    return np.where(inside, v, np.nan)


class _Fit:
    """Unknowns: log f, centre (2), k (3), the camera's angle against the motion sensor (3), its delay."""

    STEP = np.array([1e-4, 0.05, 0.05, 1e-4, 1e-4, 1e-4, 1e-4, 1e-4, 1e-4, 1e-4])

    def __init__(self, turning, t, small, n, pairs, guess: Lens):
        self.turning, self.n, self.guess = turning, n, guess
        self.ta, self.tb = t[pairs[:, 0]], t[pairs[:, 1]]
        self.a, self.b = small[pairs[:, 0]], small[pairs[:, 1]]
        rows, cols = small.shape[1:]
        step = max(1, cols // 32)
        r, c = np.meshgrid(np.arange(step // 2, rows, step), np.arange(step // 2, cols, step), indexing="ij")
        self.r, self.c = r.ravel(), c.ravel()
        self.seen = self.a[:, self.r, self.c]
        self.seen = self.seen - self.seen.mean(1, keepdims=True)
        self.contrast = self.seen.std(1, keepdims=True) + 1e-9

    def lens(self, x) -> Lens:
        g = self.guess
        return Lens(g.rows, g.cols, g.f * float(np.exp(x[0])), g.row0 + float(x[1]), g.col0 + float(x[2]), tuple(map(float, x[3:6])))

    def miss(self, x) -> np.ndarray:
        lens, M, n = self.lens(x), rot_exp(x[6:9]), self.n
        rays = lens.rays(self.r * n + (n - 1) / 2, self.c * n + (n - 1) / 2)
        turn = M @ self.turning.at(self.ta - x[9]).transpose(0, 2, 1) @ self.turning.at(self.tb - x[9]) @ M.T
        row, col = lens.project(rays @ turn)
        got = _sample(self.b, (row - (n - 1) / 2) / n, (col - (n - 1) / 2) / n)
        both = self.seen - got
        return (both - np.nanmean(both, 1, keepdims=True)) / self.contrast

    def cost(self, x) -> float:
        return float(np.nanmedian(np.abs(self.miss(x))))

    def solve(self, x, free=slice(None), rounds: int = 25) -> np.ndarray:
        """Damped least squares; points that fit far worse than most count for little."""
        x, damp = x.copy(), 1e-3
        which = np.arange(len(x))[free]
        for _ in range(rounds):
            r = self.miss(x)
            J = []
            for i in which:
                d = np.zeros(len(x))
                d[i] = self.STEP[i]
                J.append((self.miss(x + d) - self.miss(x - d)).ravel() / (2 * self.STEP[i]))
            J, r = np.column_stack(J), r.ravel()
            ok = np.isfinite(r) & np.isfinite(J).all(1)
            J, r = J[ok], r[ok]
            limit = 2 * np.median(np.abs(r)) + 1e-9
            w = 1 / (1 + (r / limit) ** 2)
            H, g = J.T @ (w[:, None] * J), J.T @ (w * r)
            before = self.cost(x)
            for _ in range(8):
                d = np.zeros(len(x))
                d[which] = -np.linalg.solve(H + damp * np.diag(np.diag(H)), g)
                if self.cost(x + d) <= before:
                    x, damp = x + d, damp / 5
                    break
                damp *= 10
            else:
                break
            if before - self.cost(x) < 1e-6 * before:
                break
        return x


def calibrate(turning, t: np.ndarray, frames: list, guess: Lens, ready_s: float, slack_s: float = 0.4, most: int = 240) -> tuple[Lens, dict]:
    """The lens, from pictures of something distant taken while the rig turned on the spot. `turning` is the gyro's account
    of it (bench.Turning); `guess` needs only f, from the lens's focal length over the pixel size."""
    if np.asarray(frames[0]).shape != (guess.rows, guess.cols):
        raise ValueError(f"the pictures are {np.asarray(frames[0]).shape}, not {(guess.rows, guess.cols)}")
    n = max(1, guess.cols // 160)
    small = np.stack([_blocks(np.asarray(f, np.float32), n) for f in frames])
    # A closed shutter repeats its last picture.
    fresh = np.concatenate([[True], (small[1:] != small[:-1]).any((1, 2))])
    usable = np.flatnonzero(fresh & (t > turning.t[0] + ready_s) & (t + slack_s < turning.t[-1]))
    R, pairs = turning.at(t), []
    for k in usable:  # pairs far enough apart to feel the bend, near enough to share most of the view
        for j in range(k + 1, min(k + 7, len(t))):
            turned = np.degrees(np.arccos(np.clip((np.trace(R[k].T @ R[j]) - 1) / 2, -1, 1)))
            if fresh[j] and 5 < turned < 20 and t[j] + slack_s < turning.t[-1]:
                pairs.append((k, j))
                break
    if len(pairs) < 60:
        raise ValueError(f"only {len(pairs)} pairs of pictures with 5 to 20 degrees of turning between them, 60 are needed")
    pairs = np.array(pairs)[np.unique(np.linspace(0, len(pairs) - 1, most).astype(int))]

    x = np.zeros(10)
    rough = _Fit(turning, t, _blocks(small, 4), 4 * n, pairs, guess)
    x[9] = min(np.arange(-0.1, slack_s, 0.01), key=lambda d: rough.cost(np.r_[x[:9], d]))
    x = rough.solve(x, [0, 3, 6, 7, 8, 9])  # the centre and the finer bend show only in sharp pictures
    fit = _Fit(turning, t, small, n, pairs, guess)
    x = fit.solve(x)
    left = np.nanstd(fit.miss(x), 1)
    keep = left < 4 * np.median(left)
    fit = _Fit(turning, t, small, n, pairs[keep], guess)
    x = fit.solve(x)
    lens = fit.lens(x)

    # Each half of the recording by itself: how differently would they point the same pixel?
    halves = [_Fit(turning, t, small, n, p, guess) for p in np.array_split(pairs[keep], 2)]
    rows, cols = np.meshgrid(np.linspace(0, guess.rows - 1, 15), np.linspace(0, guess.cols - 1, 15), indexing="ij")
    middle = np.abs(cols - guess.col0) <= guess.rows / 2  # the square that is used
    rays = []
    for h in halves:
        y = h.solve(x)
        rays.append(h.lens(y).rays(rows[middle], cols[middle]) @ rot_exp(y[6:9]))  # in the motion sensor's axes
    apart = np.degrees(np.linalg.norm(rays[0] - rays[1], axis=1))
    return lens, {"halves_apart_deg": float(apart.max()), "unexplained": float(np.median(left[keep])),
                  "pairs_used": int(keep.sum()), "delay_s": float(x[9])}
