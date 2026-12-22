"""A downward-looking pinhole LWIR camera: rendering (simulator side) and orthorectification
(estimator side, the motion compensation step).

Frames: navigation is east/north/up; body is x forward, y left, z up; the camera looks along
body -z with image rows running from the body's front to its back and columns from left to
right.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .maps import GeoGrid, bilinear

COUNTS_PER_K = 80.0  # radiometric scale of the simulated 14-bit output
COUNTS_AT_280K = 8192.0


def rot_zyx(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """Body-to-navigation rotation R = Rz(yaw) Ry(pitch) Rx(roll)."""
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    return np.array(
        [
            [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
            [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
            [-sp, cp * sr, cp * cr],
        ]
    )


def rot_exp(v: np.ndarray) -> np.ndarray:
    """Rotation matrix of a rotation vector (Rodrigues)."""
    a = math.sqrt(float(v @ v))
    K = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]])
    if a < 1e-9:
        return np.eye(3) + K
    return np.eye(3) + math.sin(a) / a * K + (1 - math.cos(a)) / (a * a) * (K @ K)


def rot_log(R: np.ndarray) -> np.ndarray:
    """Rotation vector of a small rotation matrix (well under half a turn)."""
    w = 0.5 * np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    s = math.sqrt(float(w @ w))
    return w if s < 1e-9 else w * (math.asin(min(1.0, s)) / s)


def rpy_from_rot(R: np.ndarray) -> np.ndarray:
    return np.array([math.atan2(R[2, 1], R[2, 2]), -math.asin(max(-1.0, min(1.0, R[2, 0]))), math.atan2(R[1, 0], R[0, 0])])


@dataclass(frozen=True)
class Camera:
    n_px: int = 96  # square frame after binning; a 640x512 core binned and cropped
    hfov_deg: float = 60.0

    @property
    def f_px(self) -> float:
        return (self.n_px / 2) / math.tan(math.radians(self.hfov_deg) / 2)

    @property
    def c_px(self) -> float:
        return (self.n_px - 1) / 2

    def rays_body(self) -> np.ndarray:
        """(n, n, 3) body-frame ray directions with z = -1."""
        k = (np.arange(self.n_px) - self.c_px) / self.f_px
        rows, cols = np.meshgrid(k, k, indexing="ij")
        return np.stack([-rows, -cols, -np.ones_like(rows)], axis=-1)


def ray_ground(dem: GeoGrid, pos: np.ndarray, d_n: np.ndarray, iters: int = 4):
    """Distance factor t so that pos + t*d_n meets the terrain, by fixed-point iteration on
    the DEM height (converges for the gentle slopes the simulator makes)."""
    dz = -d_n[..., 2]
    h = dem.sample(pos[0], pos[1])
    t = (pos[2] - h) / dz
    for _ in range(iters):
        g = dem.sample(pos[0] + t * d_n[..., 0], pos[1] + t * d_n[..., 1])
        t = (pos[2] - g) / dz
    return t


def render(
    camera: Camera,
    world: GeoGrid,
    dem: GeoGrid,
    pos: np.ndarray,
    rpy: np.ndarray,
    rng: np.random.Generator,
    netd_k: float = 0.05,
    fpn: np.ndarray | None = None,
) -> np.ndarray:
    """A simulated frame in uint16 counts from the true pose, ray-cast onto the DEM."""
    R = rot_zyx(*rpy)
    d_n = camera.rays_body() @ R.T
    t = ray_ground(dem, pos, d_n)
    temp = world.sample(pos[0] + t * d_n[..., 0], pos[1] + t * d_n[..., 1])
    temp = np.where(np.isfinite(temp), temp, 280.0)
    # Optics and detector: a small blur, temporal noise, residual fixed pattern after shutter NUC.
    temp = 0.25 * temp + 0.125 * (np.roll(temp, 1, 0) + np.roll(temp, -1, 0) + np.roll(temp, 1, 1) + np.roll(temp, -1, 1))
    temp = temp + rng.normal(0.0, netd_k, temp.shape)
    if fpn is not None:
        temp = temp + fpn
    counts = np.round(COUNTS_AT_280K + COUNTS_PER_K * (temp - 280.0))
    return np.clip(counts, 0, 16383).astype(np.uint16)


def orthorectify(camera: Camera, counts: np.ndarray, rpy, agl_m: float, gsd_m: float, m_px: int, centre=(0.0, 0.0)):
    """Resample a frame onto a north-up ground patch of m_px x m_px at gsd_m, centred on the
    nadir point (or `centre` metres east and north of it), assuming flat ground agl_m below. This removes attitude and altitude from
    the image so frames compare with each other and with the map. Returns (patch in kelvin,
    fraction of the patch the frame covered)."""
    R = rot_zyx(*rpy)
    k = (np.arange(m_px) - (m_px - 1) / 2) * gsd_m
    d_e = np.broadcast_to(k[None, :], (m_px, m_px)) + centre[0]
    d_n = np.broadcast_to(-k[:, None], (m_px, m_px)) + centre[1]
    d_nav = np.stack([d_e, d_n, np.full((m_px, m_px), -agl_m)], axis=-1)
    d_b = d_nav @ R  # R^T applied to each row vector
    z = -d_b[..., 2]
    ok = z > 1e-6
    z = np.where(ok, z, 1.0)
    i = camera.c_px - camera.f_px * d_b[..., 0] / z
    j = camera.c_px - camera.f_px * d_b[..., 1] / z
    temp = (counts.astype(np.float64) - COUNTS_AT_280K) / COUNTS_PER_K + 280.0
    patch = np.where(ok, bilinear(temp, i, j), np.nan)
    return patch, float(np.isfinite(patch).mean())
