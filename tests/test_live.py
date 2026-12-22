"""Against the clock: late matches still count, a slow matcher does not hold up the fixes."""

import dataclasses
import json
import socket
import time
from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
from test_pipeline import PositionMatcher

from gpsdenied.estimator import EkfConfig, ThermalInertialEkf
from gpsdenied.evaluate import horizontal_errors
from gpsdenied.live import Clock, UdpSender, fly_live


def estimator(flight, matcher, background=None, **config):
    return ThermalInertialEkf(flight.camera_model, flight.reference_grid, flight.dem_grid, flight.frame, flight.initial_state,
                              EkfConfig(**config), matcher, background)


class Late(Future):
    """An answer that is ready only once the flight is `lag` seconds past the picture."""

    def __init__(self, est, answer, lag):
        super().__init__()
        self.est, self.ready = est, est.t + lag
        self.set_result(answer)

    def done(self):
        return self.est.t >= self.ready


class LateExecutor:
    est, lag = None, 0.0

    def submit(self, match, *args):
        return Late(self.est, match(*args), self.lag)


def fly_with_lag(flight, lag):
    slow = LateExecutor()
    est = estimator(flight, PositionMatcher(flight, 1.0), slow, map_period_s=2.0)
    slow.est, slow.lag = est, lag
    fixes = [f for e in flight.events() if (f := est.process(e))]
    return est, fixes


def test_a_late_match_corrects_the_moment_of_its_picture(flight):
    """At 20 m/s a 1.5 s old match is 30 m behind; used as if new it would ruin the fix. Started
    40 m off, so the matches have work to do."""
    init = flight.init.copy()
    init[1:3] += (30.0, -26.0)
    init[7] = 30.0
    moved = dataclasses.replace(flight, init=init)
    (_, prompt), (est, late) = fly_with_lag(moved, 0.0), fly_with_lag(moved, 1.5)
    assert np.median(est.match_lag_s) >= 1.5
    assert est.stats["map_used"] > 20 and est.stats["map_gated"] <= 1
    settled = len(late) // 2
    p95 = [np.percentile(horizontal_errors(moved, f)[settled:], 95) for f in (prompt, late)]
    assert p95[1] < 6
    assert p95[1] < p95[0] + 1.5


class SlowMatcher(PositionMatcher):
    def match(self, patch, east_m, north_m):
        time.sleep(0.1)  # 0.5 s of flight at 5 times the speed
        return super().match(patch, east_m, north_m)


def test_a_slow_matcher_does_not_hold_up_the_fixes(flight):
    speed = 5.0
    clock = Clock(speed)
    with ThreadPoolExecutor(1) as pool:
        est = estimator(flight, SlowMatcher(flight, 1.0), pool)
        began = time.perf_counter()
        done = fly_live(est, flight.events(), clock, lambda fix: None)
        took = time.perf_counter() - began
    assert 60 / speed <= took + 0.05  # nothing is handed over before it is due
    s = done.summary()
    assert abs(s["rate_hz"] - 10) < 0.01
    assert s["late_p50_ms"] < 100  # of flight time; waiting for each match would cost 500
    assert est.stats["map_used"] > 30
    assert np.percentile(horizontal_errors(flight, done.fixes), 95) < 10


def test_fixes_go_out_as_datagrams(flight):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as inbox:
        inbox.bind(("127.0.0.1", 0))
        inbox.settimeout(2)
        est = estimator(flight, None)
        fix = next(f for e in flight.events() if (f := est.process(e)))
        UdpSender("127.0.0.1", inbox.getsockname()[1], flight.frame)(fix)
        got = json.loads(inbox.recv(2000))
    assert abs(got["lat"] - fix.lat_deg) < 1e-7 and abs(got["lon"] - fix.lon_deg) < 1e-7
    east, north, _ = flight.frame.to_local(fix.lat_deg, fix.lon_deg)
    assert abs(got["east_m"] - east) < 0.01 and abs(got["north_m"] - north) < 0.01
