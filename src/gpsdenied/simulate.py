"""Turns a ground-truth flight into the sensor streams of a night flight, with errors."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .camera import Camera, render, rot_log, rot_zyx
from .dataset import Dataset
from .maps import GeoGrid
from .synthetic import make_scene
from .trajectory import G, Truth, fly


@dataclass(frozen=True)
class SimConfig:
    seed: int = 1
    duration_s: float = 1800.0
    map_size_m: float = 9600.0
    gsd_m: float = 3.0
    imu_hz: int = 50
    frame_hz: int = 5  # any LWIR core reaches this, including export-limited 9 Hz ones
    aux_hz: int = 10  # barometer and altimeter
    # 1-sigma sensor errors, typical of small MEMS parts
    accel_bias: float = 0.03
    accel_noise: float = 0.05
    gyro_bias_dps: float = 0.01  # left after averaging at rest before take-off
    gyro_noise_dps: float = 0.05
    tilt_bias_deg: float = 0.7  # with the wander, 1 deg RMS: a small AHRS in motion
    tilt_wander_deg: float = 0.7
    yaw_bias_deg: float = 2.0
    yaw_wander_deg: float = 0.5
    baro_bias_m: float = 5.0
    altimeter_dropout: float = 0.02
    init_sigma_pos_m: float = 5.0
    init_sigma_vel_mps: float = 0.5
    map_difference_k: float = 0.5  # detail in the night scene that the map does not have
    # Frames in this time span show nothing but noise (fog, cloud, or a stuck shutter).
    blind_from_s: float = 0.0
    blind_for_s: float = 0.0


def gauss_markov(n: int, dt: float, tau: float, sigma: float, rng: np.random.Generator) -> np.ndarray:
    a = math.exp(-dt / tau)
    w = rng.normal(0.0, sigma * math.sqrt(1 - a * a), n)
    out = np.empty(n)
    x = rng.normal(0.0, sigma)
    for k in range(n):
        x = a * x + w[k]
        out[k] = x
    return out


def simulate(cfg: SimConfig, scene: tuple[GeoGrid, GeoGrid, GeoGrid] | None = None, truth: Truth | None = None,
             camera: Camera | None = None) -> Dataset:
    """A flight over a made-up scene, or over a given (dem, reference, world) along a given path."""
    dem, reference, world = scene or make_scene(cfg.map_size_m, cfg.gsd_m, cfg.seed, difference_k=cfg.map_difference_k)
    rng = np.random.default_rng([cfg.seed, 1])
    if truth is None:
        lo = -cfg.map_size_m / 2 + 1000.0
        truth = fly(dem, cfg.duration_s, cfg.imu_hz, rng, (lo, lo))
    n = len(truth.t)
    dt = 1.0 / cfg.imu_hz

    rpy_err = np.empty((n, 3))
    for axis, bias, wander in ((0, cfg.tilt_bias_deg, cfg.tilt_wander_deg), (1, cfg.tilt_bias_deg, cfg.tilt_wander_deg),
                               (2, cfg.yaw_bias_deg, cfg.yaw_wander_deg)):
        err = rng.normal(0, bias) + gauss_markov(n, dt, 100.0, wander, rng) + rng.normal(0, 0.05, n)
        rpy_err[:, axis] = np.radians(err)
    accel = np.empty((n, 3))
    accel_bias = rng.normal(0, cfg.accel_bias, 3)
    gyro = np.zeros((n, 3))
    R_prev = rot_zyx(*truth.rpy[0])
    for k in range(n):
        R = rot_zyx(*truth.rpy[k])
        accel[k] = R.T @ (truth.acc[k] + (0.0, 0.0, G))
        gyro[k] = rot_log(R_prev.T @ R) / dt
        R_prev = R
    gyro += np.radians(rng.normal(0, cfg.gyro_bias_dps, 3) + rng.normal(0, cfg.gyro_noise_dps, (n, 3)))
    accel += accel_bias + rng.normal(0, cfg.accel_noise, (n, 3))

    aux = np.arange(0, n, cfg.imu_hz // cfg.aux_hz)
    baro = truth.pos[aux, 2] + rng.normal(0, cfg.baro_bias_m) + gauss_markov(len(aux), 1 / cfg.aux_hz, 600.0, 2.0, rng)
    baro += rng.normal(0, 0.3, len(aux))
    # Altimeter: slant range along the body's down axis.
    ranges = np.empty(len(aux))
    for i, k in enumerate(aux):
        d = -rot_zyx(*truth.rpy[k])[:, 2]
        p = truth.pos[k]
        r = (p[2] - float(dem.sample(p[0], p[1]))) / -d[2]
        for _ in range(3):
            r = (p[2] - float(dem.sample(p[0] + r * d[0], p[1] + r * d[1]))) / -d[2]
        ranges[i] = r
    ranges += rng.normal(0, 0.1 + 0.005 * np.nan_to_num(ranges))  # NaN, no return, stays NaN
    ranges[rng.random(len(aux)) < cfg.altimeter_dropout] = np.nan

    camera = camera or Camera()
    fpn = rng.normal(0, 0.05, (camera.n_px, camera.n_px))
    idx = np.arange(0, n, cfg.imu_hz // cfg.frame_hz)
    frames = np.empty((len(idx), camera.n_px, camera.n_px), np.uint16)
    for i, k in enumerate(idx):
        if cfg.blind_from_s <= truth.t[k] < cfg.blind_from_s + cfg.blind_for_s:
            frames[i] = np.clip(rng.normal(8192, 6, frames[i].shape), 0, 16383)
        else:
            frames[i] = render(camera, world, dem, truth.pos[k], truth.rpy[k], rng, fpn=fpn)

    init = np.concatenate([
        [0.0],
        truth.pos[0] + rng.normal(0, cfg.init_sigma_pos_m, 3),
        truth.vel[0] + rng.normal(0, cfg.init_sigma_vel_mps, 3),
        [cfg.init_sigma_pos_m, cfg.init_sigma_vel_mps],
    ])
    return Dataset(
        origin=np.array([17.0, 78.0, 0.0]),
        camera=np.array([camera.n_px, camera.hfov_deg]),
        init=init,
        imu_t=truth.t, imu_accel=accel, imu_gyro=gyro, imu_rpy=truth.rpy + rpy_err,
        baro_t=truth.t[aux], baro_alt=baro,
        altimeter_t=truth.t[aux], altimeter_range=ranges,
        frame_t=truth.t[idx], frames=frames,
        dem=dem.data, reference=reference.data, map_georef=np.array([dem.gsd_m, dem.east0_m, dem.north0_m]),
        truth_t=truth.t, truth_pos=truth.pos,
    )
