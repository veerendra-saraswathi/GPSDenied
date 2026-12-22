"""A recorded or simulated flight: sensor streams, maps, start state and (if known) truth.

One `.npz` file holds everything, so a field recording converted to this layout runs through
the same estimator and evaluation as a simulated flight.
"""

from __future__ import annotations

import heapq
from collections.abc import Iterator
from dataclasses import dataclass, fields

import numpy as np

from .camera import Camera
from .events import AltimeterSample, BaroSample, Event, ImuSample, InitialState, ThermalFrame
from .geo import LocalFrame
from .maps import GeoGrid


@dataclass
class Dataset:
    origin: np.ndarray  # lat, lon (deg), ellipsoidal height (m) of the local frame
    camera: np.ndarray  # n_px, hfov_deg
    init: np.ndarray  # t, east, north, up, ve, vn, vu, sigma_pos, sigma_vel
    imu_t: np.ndarray
    imu_accel: np.ndarray
    imu_gyro: np.ndarray
    imu_rpy: np.ndarray
    baro_t: np.ndarray
    baro_alt: np.ndarray
    altimeter_t: np.ndarray
    altimeter_range: np.ndarray
    frame_t: np.ndarray
    frames: np.ndarray
    dem: np.ndarray
    reference: np.ndarray
    map_georef: np.ndarray  # gsd, east of column 0, north of row 0
    truth_t: np.ndarray
    truth_pos: np.ndarray  # east, north, up

    @property
    def frame(self) -> LocalFrame:
        return LocalFrame(*map(float, self.origin))

    @property
    def camera_model(self) -> Camera:
        return Camera(int(self.camera[0]), float(self.camera[1]))

    @property
    def dem_grid(self) -> GeoGrid:
        return GeoGrid(self.dem, *map(float, self.map_georef))

    @property
    def reference_grid(self) -> GeoGrid:
        return GeoGrid(self.reference, *map(float, self.map_georef))

    @property
    def initial_state(self) -> InitialState:
        i = self.init
        lat, lon, h = self.frame.to_geodetic(i[1], i[2], i[3])
        return InitialState(float(i[0]), float(lat), float(lon), float(h), i[4:7].copy(), float(i[7]), float(i[8]))

    def events(self) -> Iterator[Event]:
        """Every sample in time order; at equal times the IMU comes first."""
        streams = [
            ((float(t), 0, ImuSample(float(t), a, w, r)) for t, a, w, r in zip(self.imu_t, self.imu_accel, self.imu_gyro, self.imu_rpy)),
            ((float(t), 1, BaroSample(float(t), float(z))) for t, z in zip(self.baro_t, self.baro_alt)),
            ((float(t), 2, AltimeterSample(float(t), float(z))) for t, z in zip(self.altimeter_t, self.altimeter_range)),
            ((float(t), 3, ThermalFrame(float(t), f)) for t, f in zip(self.frame_t, self.frames)),
        ]
        for _, _, event in heapq.merge(*streams, key=lambda x: x[:2]):
            yield event

    def save(self, path) -> None:
        np.savez_compressed(path, **{f.name: getattr(self, f.name) for f in fields(self)})

    @classmethod
    def load(cls, path) -> Dataset:
        with np.load(path, allow_pickle=False) as z:
            return cls(**{f.name: z[f.name] for f in fields(cls)})
