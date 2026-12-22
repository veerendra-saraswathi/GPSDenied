"""The sensor events an estimator consumes and the position fixes it produces.

The same types come from the simulator and from a recorded dataset, and would come from a
live sensor driver on the vehicle, so an estimator never knows which it is fed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class ImuSample:
    """Body-frame specific force (m/s^2, x forward, y left, z up), mean angular rate since the
    previous sample (rad/s, same axes), and the attitude the vehicle's own AHRS reports (roll,
    pitch, yaw in radians; yaw counter-clockwise from east). The estimator uses the AHRS only
    to start: in motion it is about 1 deg off, which is 8 m on the ground from 480 m up."""

    t: float
    accel_b: np.ndarray
    gyro_b: np.ndarray
    rpy_ahrs: np.ndarray


@dataclass(frozen=True)
class BaroSample:
    t: float
    alt_m: float  # pressure altitude, biased and drifting


@dataclass(frozen=True)
class AltimeterSample:
    t: float
    range_m: float  # slant range along the body's down axis to the ground; NaN if no return


@dataclass(frozen=True)
class ThermalFrame:
    t: float
    counts: np.ndarray  # uint16 radiometric counts, rows x cols, downward-looking LWIR camera


Event = ImuSample | BaroSample | AltimeterSample | ThermalFrame


@dataclass(frozen=True)
class InitialState:
    """Where the vehicle was when navigation started, e.g. the surveyed launch point or the
    last trusted fix before GNSS was lost."""

    t: float
    lat_deg: float
    lon_deg: float
    alt_m: float
    vel_enu: np.ndarray
    sigma_pos_m: float = 5.0
    sigma_vel_mps: float = 1.0


@dataclass(frozen=True)
class PositionFix:
    """The estimator's output: a position for the vehicle's own autopilot and pilot."""

    t: float
    lat_deg: float
    lon_deg: float
    alt_m: float
    sigma_h_m: float  # 1-sigma horizontal uncertainty the estimator claims
    since_absolute_s: float  # time since the last absolute (map) correction
    flags: dict = field(default_factory=dict)
