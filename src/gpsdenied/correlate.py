"""Image registration by normalised cross-correlation (NCC), used frame-to-frame for visual
odometry and frame-to-map for absolute fixes.

Plain phase correlation was tried for visual odometry and dropped: it whitens the spectrum,
so it locks onto the camera's fixed-pattern noise and reports no motion at all."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _fill(a: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=np.float64)
    bad = ~np.isfinite(a)
    if bad.any():
        a = a.copy()
        a[bad] = np.nanmean(a) if (~bad).any() else 0.0
    return a


def _parabolic(m1: float, m0: float, p1: float) -> float:
    den = m1 - 2 * m0 + p1
    return 0.0 if abs(den) < 1e-12 else float(np.clip(0.5 * (m1 - p1) / den, -0.5, 0.5))


def box_blur(a: np.ndarray, k: int) -> np.ndarray:
    """Mean over a (2k+1)^2 box, edges clamped."""
    p = np.pad(a, k, mode="edge").astype(np.float64)
    ii = np.pad(np.cumsum(np.cumsum(p, 0), 1), ((1, 0), (1, 0)))
    n = 2 * k + 1
    s = ii[n:, n:] - ii[:-n, n:] - ii[n:, :-n] + ii[:-n, :-n]
    return s / (n * n)


def high_pass(a: np.ndarray, k: int) -> np.ndarray:
    """Remove detail wider than about 2k pixels. Slow temperature gradients differ from night
    to night and make every position look alike; edges and small features do not."""
    a = _fill(a)
    return a - box_blur(a, k)


@dataclass(frozen=True)
class Match:
    row: float  # template centre in window pixel coordinates (sub-pixel)
    col: float
    score: float  # NCC at the peak, -1..1
    distinct: float  # peak / best peak outside the exclusion zone; higher is less ambiguous


def ncc_match(window: np.ndarray, template: np.ndarray, exclude_px: int = 8) -> Match:
    """Normalised cross-correlation of `template` over every position fully inside `window`."""
    w = _fill(window)
    t = _fill(template)
    m0, m1 = t.shape
    n = t.size
    t = t - t.mean()
    tn = np.linalg.norm(t)
    if tn < 1e-9:
        return Match(0.0, 0.0, 0.0, 0.0)
    t /= tn
    h0, h1 = w.shape[0] - m0 + 1, w.shape[1] - m1 + 1
    corr = np.fft.ifft2(np.fft.fft2(w) * np.conj(np.fft.fft2(t, s=w.shape))).real[:h0, :h1]
    ii = np.pad(np.cumsum(np.cumsum(w, 0), 1), ((1, 0), (1, 0)))
    ii2 = np.pad(np.cumsum(np.cumsum(w * w, 0), 1), ((1, 0), (1, 0)))

    def box(s):
        return s[m0:, m1:] - s[:-m0, m1:] - s[m0:, :-m1] + s[:-m0, :-m1]

    s1 = box(ii)[:h0, :h1]
    s2 = box(ii2)[:h0, :h1]
    var = np.maximum(s2 - s1 * s1 / n, 1e-9)
    score = corr / np.sqrt(var)
    r, c = np.unravel_index(int(np.argmax(score)), score.shape)
    peak = float(score[r, c])
    dr = _parabolic(score[r - 1, c], peak, score[r + 1, c]) if 0 < r < h0 - 1 else 0.0
    dc = _parabolic(score[r, c - 1], peak, score[r, c + 1]) if 0 < c < h1 - 1 else 0.0
    masked = score.copy()
    masked[max(0, r - exclude_px) : r + exclude_px + 1, max(0, c - exclude_px) : c + exclude_px + 1] = -np.inf
    second = float(masked.max()) if np.isfinite(masked).any() else -1.0
    distinct = peak / second if second > 1e-6 else np.inf
    return Match(r + dr + (m0 - 1) / 2, c + dc + (m1 - 1) / 2, peak, float(distinct))
