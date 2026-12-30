import numpy as np
import pytest

from gpsdenied import bench
from gpsdenied.camera import Camera, rot_exp
from gpsdenied.recording import ALTIMETER, FRAME, NAMES, RTK, Recording


def test_finds_a_drifting_clock_under_late_arrivals():
    rng = np.random.default_rng(1)
    true = np.arange(0, 600, 0.1)
    sensor = (true + 77.0) * (1 + 50e-6)
    host = true + 0.004 + rng.exponential(0.003, len(true))
    t, info = bench.common_times(host, sensor)
    np.testing.assert_allclose(t, true + 0.004, atol=3e-4)
    assert info["drift_ppm"] == pytest.approx(-50, abs=1)


def test_time_of_day_may_pass_midnight_but_a_reset_clock_is_refused():
    true = np.arange(0, 100, 0.2)
    t, _ = bench.common_times(true + 0.01, (true + 86400 - 40) % 86400, 86400.0)
    np.testing.assert_allclose(t, true + 0.01, atol=1e-6)
    with pytest.raises(ValueError, match="backwards"):
        bench.common_times(true, true % 40)


def test_turning_seen_in_pictures():
    camera, rng = Camera(96, 60.0), np.random.default_rng(3)
    rays = camera.rays_body().reshape(-1, 3)
    unit = rays / np.linalg.norm(rays, axis=1)[:, None]
    waves = rng.normal(0, 14, (3, 30))
    picture = lambda R: np.cos((unit @ R.T) @ waves).sum(1).reshape(96, 96)
    turn = np.radians([1.5, -2.0, 3.0])
    found, left = bench.turn_between(camera, picture(np.eye(3)), picture(rot_exp(turn)) + 5.0, np.zeros(3))
    np.testing.assert_allclose(np.degrees(found), np.degrees(turn), atol=0.02)
    assert left < 0.05


@pytest.fixture(scope="module")
def first(tmp_path_factory):
    path = tmp_path_factory.mktemp("bench") / "one.gdrec"
    truth = bench.simulate(path, seed=11)  # 90 s: a shorter one leaves the altimeter uncertain
    return truth, bench.check(Recording(path), 60.0)


def test_finds_known_delays_and_angle(first):
    truth, r = first
    assert r["problems"] == []
    for kind in (FRAME, ALTIMETER, RTK):
        assert r["delays"][NAMES[kind]]["delay_s"] == pytest.approx(truth[NAMES[kind]], abs=bench.CLOCK_MARK_S / 2)
    np.testing.assert_allclose(r["delays"]["camera"]["angle_deg"], (0.8, -0.5, 1.2), atol=bench.ANGLE_MARK_DEG / 2)
    assert all(ok for _, ok, _ in bench.judge(r, r))


def test_a_delay_that_moved_fails(first):
    r = first[1]
    moved = {**r, "delays": {**r["delays"], "camera": {**r["delays"]["camera"], "delay_s": r["delays"]["camera"]["delay_s"] + 0.008}}}
    assert [name for name, ok, _ in bench.judge(r, moved) if not ok] == ["camera clock"]
    without = {**r, "delays": {k: v for k, v in r["delays"].items() if k != "RTK"}}
    assert ("RTK clock", False, "not measured") in bench.judge(without, None)


def test_a_wrong_lens_angle_shows(tmp_path):
    bench.simulate(tmp_path / "b", seed=12, duration_s=40.0, hfov_deg=62.0)
    r = bench.check(Recording(tmp_path / "b"), 60.0)
    assert [name for name, ok, _ in bench.judge(r, None) if name == "lens angle" and not ok] == ["lens angle"]


def test_a_rig_that_was_not_still_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "STILL_S", 0.0)
    bench.simulate(tmp_path / "c", seed=13, duration_s=40.0)
    monkeypatch.undo()
    assert any("not still" in p for p in bench.check(Recording(tmp_path / "c"), 60.0)["problems"])
