"""Runs an estimator over a dataset and scores it against the requirement."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

import numpy as np

from .dataset import Dataset
from .estimator import EkfConfig, MapMatcher, ThermalInertialEkf
from .events import PositionFix, ThermalFrame

REQUIRED_M = 10.0
REQUIRED_HZ = 10.0


@dataclass
class Report:
    duration_s: float
    range_km: float  # greatest straight-line distance from the start
    path_km: float
    fixes: int
    rate_hz: float
    max_gap_s: float  # longest time between two fixes
    rms_m: float
    p50_m: float
    p95_m: float
    max_m: float
    within_10m: float  # fraction of fixes
    within_claimed: float  # fraction inside the 95 % circle the estimator claims
    realtime_factor: float  # flight time / computing time
    p99_event_ms: float  # slowest thermal frames, the heaviest step
    stats: dict

    @property
    def passed(self) -> bool:
        """The requirement gives no percentile, so this project reads it as 95 % of fixes
        within 10 m, delivered at 10 Hz, computed faster than real time."""
        return self.p95_m <= REQUIRED_M and self.rate_hz >= REQUIRED_HZ * 0.999 and self.realtime_factor > 1.0

    def as_dict(self) -> dict:
        return {**asdict(self), "passed": self.passed}


def run(data: Dataset, config: EkfConfig | None = None, matcher: MapMatcher | None = None) -> tuple[list[PositionFix], float, np.ndarray, dict]:
    est = ThermalInertialEkf(data.camera_model, data.reference_grid, data.dem_grid, data.frame, data.initial_state, config,
                            matcher)
    fixes: list[PositionFix] = []
    frame_ms: list[float] = []
    busy = 0.0
    for event in data.events():
        t0 = time.perf_counter()
        fix = est.process(event)
        spent = time.perf_counter() - t0
        busy += spent
        if isinstance(event, ThermalFrame):
            frame_ms.append(spent * 1e3)
        if fix is not None:
            fixes.append(fix)
    return fixes, busy, np.array(frame_ms), est.stats


def horizontal_errors(data: Dataset, fixes: list[PositionFix]) -> np.ndarray:
    t = np.array([f.t for f in fixes])
    e, n, _ = data.frame.to_local(np.array([f.lat_deg for f in fixes]), np.array([f.lon_deg for f in fixes]))
    te = np.interp(t, data.truth_t, data.truth_pos[:, 0])
    tn = np.interp(t, data.truth_t, data.truth_pos[:, 1])
    return np.hypot(e - te, n - tn)


def evaluate(data: Dataset, config: EkfConfig | None = None, matcher: MapMatcher | None = None) -> Report:
    fixes, busy, frame_ms, stats = run(data, config, matcher)
    err = horizontal_errors(data, fixes)
    t = np.array([f.t for f in fixes])
    claimed = np.array([f.sigma_h_m for f in fixes]) * 2.448  # 95 % radius of a circular Gaussian
    pos = data.truth_pos[:, :2]
    duration = float(data.truth_t[-1] - data.truth_t[0])
    return Report(
        duration_s=duration,
        range_km=float(np.hypot(*(pos - pos[0]).T).max() / 1e3),
        path_km=float(np.hypot(*np.diff(pos, axis=0).T).sum() / 1e3),
        fixes=len(fixes),
        rate_hz=float((len(fixes) - 1) / (t[-1] - t[0])),
        max_gap_s=float(np.diff(t).max()),
        rms_m=float(np.sqrt(np.mean(err**2))),
        p50_m=float(np.percentile(err, 50)),
        p95_m=float(np.percentile(err, 95)),
        max_m=float(err.max()),
        within_10m=float(np.mean(err <= REQUIRED_M)),
        within_claimed=float(np.mean(err <= claimed)),
        realtime_factor=duration / busy,
        p99_event_ms=float(np.percentile(frame_ms, 99)),
        stats=stats,
    )
