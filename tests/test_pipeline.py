"""End to end: the requirement (10 m, 10 Hz), honesty when the camera sees nothing, recovery."""

import dataclasses

import numpy as np
import pytest

from gpsdenied.dataset import Dataset
from gpsdenied.estimator import EkfConfig
from gpsdenied.evaluate import evaluate, horizontal_errors, run


def test_events_come_in_time_order(flight):
    t = [e.t for e in flight.events()]
    assert t == sorted(t)
    assert len(t) == len(flight.imu_t) + len(flight.baro_t) + len(flight.altimeter_t) + len(flight.frame_t)


def test_meets_10_m_at_10_hz(flight):
    r = evaluate(flight)
    assert r.p95_m <= 10.0
    assert r.rate_hz == pytest.approx(10.0, abs=0.01)
    assert r.max_gap_s < 0.15
    assert r.within_claimed > 0.8


def test_map_corrects_a_bad_start(flight):
    """Started 60 m off and told so, the map brings it back. Without the map, the altimeter
    against the elevation model still pulls it part of the way; without both, nothing does."""
    init = flight.init.copy()
    init[1:3] += (45.0, -40.0)
    init[7] = 45.0
    moved = dataclasses.replace(flight, init=init)
    fixes, _, _, stats = run(moved)
    assert np.median(horizontal_errors(moved, fixes)[-100:]) < 10
    assert stats["map_used"] > 10
    no_map, *_ = run(moved, EkfConfig(use_map=False))
    assert np.median(horizontal_errors(moved, no_map)[-100:]) < 40
    neither = dataclasses.replace(moved, altimeter_range=np.full_like(moved.altimeter_range, np.nan))
    lost, *_ = run(neither, EkfConfig(use_map=False))
    assert np.median(horizontal_errors(neither, lost)[-100:]) > 50


def test_blind_camera_keeps_output_grows_uncertainty_and_recovers(flight):
    frames = flight.frames.copy()
    rng = np.random.default_rng(0)
    dark = (flight.frame_t >= 20) & (flight.frame_t < 40)
    frames[dark] = rng.normal(8192, 6, frames[dark].shape)
    data = dataclasses.replace(flight, frames=frames)
    fixes, *_ = run(data)
    t = np.array([f.t for f in fixes])
    assert np.diff(t).max() < 0.15  # still 10 Hz
    before, during = (fixes[int(np.searchsorted(t, x))] for x in (19.5, 39.5))
    assert during.sigma_h_m > 2 * before.sigma_h_m
    assert during.since_absolute_s > 19
    assert np.percentile(horizontal_errors(data, fixes)[t > 50], 95) < 10


def test_wrong_map_is_refused_not_trusted(flight):
    """Matching against another place's map must not produce confident corrections."""
    data = dataclasses.replace(flight, reference=flight.reference[::-1, ::-1].copy())
    _, _, _, stats = run(data)
    assert stats["map_used"] <= 2


def test_dataset_round_trip(flight, tmp_path):
    small = dataclasses.replace(flight, frames=flight.frames[:20], frame_t=flight.frame_t[:20])
    small.save(tmp_path / "f.npz")
    back = Dataset.load(tmp_path / "f.npz")
    for f in dataclasses.fields(Dataset):
        np.testing.assert_array_equal(getattr(back, f.name), getattr(small, f.name))
