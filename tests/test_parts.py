import math

import numpy as np
import pytest

from gpsdenied.camera import Camera, orthorectify, render, rot_exp, rot_log, rot_zyx, rpy_from_rot
from gpsdenied.correlate import high_pass, ncc_match
from gpsdenied.geo import LocalFrame
from gpsdenied.maps import GeoGrid
from gpsdenied.trajectory import fly


def test_local_frame_round_trip_and_scale():
    f = LocalFrame(17.0, 78.0, 500.0)
    e, n = np.array([0.0, 12000.0, -9000.0]), np.array([0.0, 15000.0, -8000.0])
    lat, lon, h = f.to_geodetic(e, n, 10.0)
    e2, n2, u2 = f.to_local(lat, lon, h)
    np.testing.assert_allclose(e2, e, atol=1e-6)
    np.testing.assert_allclose(n2, n, atol=1e-6)
    np.testing.assert_allclose(u2, 10.0)
    # One degree of latitude at 17 N is 110.67 km on WGS84.
    assert f.to_local(17.5, 78.0)[1] - f.to_local(16.5, 78.0)[1] == pytest.approx(110_670, abs=30)


def test_rotation_round_trip():
    rpy = np.array([0.2, -0.1, 2.5])
    np.testing.assert_allclose(rpy_from_rot(rot_zyx(*rpy)), rpy, atol=1e-12)
    v = np.array([0.01, -0.02, 0.3])
    np.testing.assert_allclose(rot_log(rot_exp(v)), v, atol=1e-12)


def test_ncc_finds_a_patch_despite_gain_offset_and_noise():
    rng = np.random.default_rng(0)
    window = rng.normal(size=(90, 90))
    patch = 3.0 * window[20:52, 37:69] + 100 + rng.normal(0, 0.5, (32, 32))
    m = ncc_match(window, patch)
    assert m.row == pytest.approx(20 + 15.5, abs=0.3)
    assert m.col == pytest.approx(37 + 15.5, abs=0.3)
    assert m.score > 0.9 and m.distinct > 1.5


def test_ncc_reports_a_flat_scene_as_no_match():
    assert ncc_match(np.random.default_rng(0).normal(size=(60, 60)), np.ones((32, 32))).score == 0.0


def test_high_pass_removes_a_slow_gradient():
    ramp = np.add.outer(np.arange(80.0), np.arange(80.0))
    assert np.abs(high_pass(ramp, 8)[10:-10, 10:-10]).max() < 1e-6


@pytest.mark.parametrize("rpy", [(0, 0, 0), (0.3, 0, 1.0), (0, 0.2, -2.0), (0.2, -0.2, 3.0)])
def test_orthorectify_puts_a_hot_spot_where_it_is(rpy):
    """A warm spot east and north of nadir stays there whatever the vehicle's attitude."""
    n = 401
    e, north = np.meshgrid((np.arange(n) - 200) * 2.0, (200 - np.arange(n)) * 2.0)
    scene = 280 + 20 * np.exp(-((e - 30) ** 2 + (north - 45) ** 2) / (2 * 8**2))
    world = GeoGrid(scene, 2.0, -400.0, 400.0)
    dem = GeoGrid(np.zeros((n, n)), 2.0, -400.0, 400.0)
    cam = Camera()
    counts = render(cam, world, dem, np.array([0.0, 0.0, 300.0]), np.array(rpy), np.random.default_rng(0))
    patch, _ = orthorectify(cam, counts, np.array(rpy), 300.0, 3.0, 64)
    r, c = np.unravel_index(np.nanargmax(patch), patch.shape)
    assert (c - 31.5) * 3 == pytest.approx(30, abs=5)
    assert (31.5 - r) * 3 == pytest.approx(45, abs=5)
    assert math.isfinite(patch[r, c])


def test_a_long_flight_with_many_turns_stays_physical_and_on_the_map():
    dem = GeoGrid(np.full((401, 401), 300.0), 10.0, -2000.0, 2000.0)
    t = fly(dem, 900, 50, np.random.default_rng(3), (-1000.0, -1000.0))
    assert np.degrees(np.abs(t.rpy[:, :2])).max() < 40
    assert np.linalg.norm(t.acc, axis=1).max() < 9.0
    assert np.hypot(t.vel[:, 0], t.vel[:, 1]).max() <= 25.0
    agl = t.pos[:, 2] - 300
    assert agl.min() > 100 and agl.max() < 500
    assert np.abs(t.pos[:, :2]).max() < 1800
    assert np.ptp(np.unwrap(t.rpy[:, 2])) > np.pi  # it did turn
