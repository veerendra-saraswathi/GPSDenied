"""Runs the estimator against the clock, as on the vehicle.

`paced` hands over each sensor sample when it is due and not before, so a recorded or simulated
flight stands in for the sensors; drivers for real sensors would take its place. If computing
falls behind, samples wait their turn and the fixes come out late, which is what gets measured.
"""

from __future__ import annotations

import json
import socket
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

import numpy as np

from .estimator import Estimator
from .events import Event, PositionFix
from .geo import LocalFrame


class Clock:
    """Flight time, running with the wall clock from the moment `start` is called."""

    def __init__(self, speed: float = 1.0):
        self.speed = speed

    def start(self, t: float) -> None:
        self.t0, self.wall0 = t, time.perf_counter()

    def now(self) -> float:
        return self.t0 + (time.perf_counter() - self.wall0) * self.speed

    def wait_until(self, t: float) -> None:
        while (left := (t - self.now()) / self.speed) > 0:
            time.sleep(left)


def paced(events: Iterable[Event], clock: Clock) -> Iterator[Event]:
    for k, event in enumerate(events):
        if k == 0:
            clock.start(event.t)
        clock.wait_until(event.t)
        yield event


@dataclass
class LiveRun:
    fixes: list[PositionFix] = field(default_factory=list)
    late_s: list[float] = field(default_factory=list)  # from the time a fix is for to its sending

    def summary(self, period_s: float = 0.1) -> dict:
        late, t = np.array(self.late_s), np.array([f.t for f in self.fixes])
        return {
            "fixes": len(t),
            "rate_hz": float((len(t) - 1) / (t[-1] - t[0])),
            "late_p50_ms": float(np.percentile(late, 50) * 1e3),
            "late_p99_ms": float(np.percentile(late, 99) * 1e3),
            "late_max_ms": float(late.max() * 1e3),
            "missed": int(np.sum(late > period_s)),  # not out before the next one was due
        }


def fly_live(estimator: Estimator, events: Iterable[Event], clock: Clock, send: Callable[[PositionFix], None]) -> LiveRun:
    out = LiveRun()
    for event in paced(events, clock):
        fix = estimator.process(event)
        if fix is not None:
            send(fix)
            out.late_s.append(clock.now() - fix.t)
            out.fixes.append(fix)
    return out


class UdpSender:
    """Sends each fix as one JSON datagram, for a display or a logger. Nothing comes back."""

    def __init__(self, host: str, port: int, frame: LocalFrame):
        self.to, self.frame = (host, port), frame
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def __call__(self, f: PositionFix) -> None:
        east, north, _ = self.frame.to_local(f.lat_deg, f.lon_deg)
        self.sock.sendto(json.dumps({
            "t": round(f.t, 3), "lat": round(f.lat_deg, 8), "lon": round(f.lon_deg, 8), "alt_m": round(f.alt_m, 2),
            "sigma_h_m": round(f.sigma_h_m, 2), "since_map_s": round(f.since_absolute_s, 2),
            "east_m": round(float(east), 2), "north_m": round(float(north), 2),  # from the start of the local frame
        }).encode(), self.to)
