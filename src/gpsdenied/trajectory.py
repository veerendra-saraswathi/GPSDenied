"""Ground-truth flights inside the envelope: up to 25 m/s, up to 500 m above ground,
coordinated turns, terrain-following climbs and descents."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .camera import rpy_from_rot
from .maps import GeoGrid

G = 9.80665


@dataclass
class Truth:
    t: np.ndarray  # (N,)
    pos: np.ndarray  # (N, 3) east, north, up (m)
    vel: np.ndarray  # (N, 3)
    acc: np.ndarray  # (N, 3)
    rpy: np.ndarray  # (N, 3) roll, pitch, yaw (rad)

    def index(self, t: float) -> int:
        dt = self.t[1] - self.t[0]
        return int(np.clip(round((t - self.t[0]) / dt), 0, len(self.t) - 1))


def fly(
    dem: GeoGrid,
    duration_s: float,
    rate_hz: float,
    rng: np.random.Generator,
    start_en: tuple[float, float],
    speed_range=(15.0, 25.0),
    agl_range=(220.0, 480.0),
    margin_m: float = 1000.0,
) -> Truth:
    """Fly to the far corner of the map first (for range), then to random waypoints."""
    e_min, e_max, n_min, n_max = dem.bounds
    lo_e, hi_e, lo_n, hi_n = e_min + margin_m, e_max - margin_m, n_min + margin_m, n_max - margin_m

    def far_corner(e, n):
        return (hi_e if e < 0.5 * (lo_e + hi_e) else lo_e, hi_n if n < 0.5 * (lo_n + hi_n) else lo_n)

    min_leg = min(1500.0, 0.4 * (hi_e - lo_e))  # always reachable, whatever the map size

    def random_wp(e, n):
        while True:
            we, wn = rng.uniform(lo_e, hi_e), rng.uniform(lo_n, hi_n)
            if math.hypot(we - e, wn - n) > min_leg:
                return we, wn

    dt = 1.0 / rate_hz
    steps = round(duration_s * rate_hz) + 1
    e, n = start_en
    wp = far_corner(e, n)
    psi = math.atan2(wp[1] - n, wp[0] - e)
    v_cmd = rng.uniform(*speed_range)
    agl_cmd = rng.uniform(*agl_range)
    v = v_cmd
    ground = float(dem.sample(e, n))
    h = ground + agl_cmd
    omega = 0.0
    vz = 0.0
    tau_omega, tau_h = 1.5, 6.0
    pos = np.empty((steps, 3))
    vel = np.empty((steps, 3))
    for k in range(steps):
        if k % 10 == 0:
            g = dem.sample(e, n)
            ground = float(g) if np.isfinite(g) else ground
        if math.hypot(wp[0] - e, wp[1] - n) < 150:
            wp = random_wp(e, n)
            v_cmd = rng.uniform(*speed_range)
            agl_cmd = rng.uniform(*agl_range)
        err = (math.atan2(wp[1] - n, wp[0] - e) - psi + math.pi) % (2 * math.pi) - math.pi
        omega_max = G * math.tan(math.radians(25)) / max(v, 1.0)
        omega += (max(-omega_max, min(omega_max, 0.6 * err)) - omega) * dt / tau_omega
        v += max(-1.0 * dt, min(1.0 * dt, v_cmd - v))
        vz_cmd = max(-3.0, min(3.0, (ground + agl_cmd - h) / tau_h))
        # Limit climb acceleration: a step here is a 15 g jolt that turns the attitude upside down.
        vz += max(-1.0 * dt, min(1.0 * dt, vz_cmd - vz))
        vel[k] = (v * math.cos(psi), v * math.sin(psi), vz)
        pos[k] = (e, n, h)
        psi += omega * dt
        e += vel[k, 0] * dt
        n += vel[k, 1] * dt
        h += vz * dt

    acc = np.gradient(vel, dt, axis=0)
    rpy = np.empty((steps, 3))
    for k in range(steps):
        f = acc[k] + (0.0, 0.0, G)  # specific force the airframe produces
        z = f / np.linalg.norm(f)
        hd = np.array([vel[k, 0], vel[k, 1], 0.0])
        x = hd - hd.dot(z) * z
        x /= np.linalg.norm(x)
        R = np.column_stack([x, np.cross(z, x), z])
        rpy[k] = rpy_from_rot(R)
    t = np.arange(steps) * dt
    return Truth(t, pos, vel, acc, rpy)
