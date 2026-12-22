"""Georeferenced raster tiles: the thermal reference map and the elevation model (DEM).

Row 0 is the north edge; column 0 the west edge. Coordinates are metres in the LocalFrame.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def bilinear(arr: np.ndarray, r, c):
    """Sample `arr` at fractional (row, col); NaN outside the array."""
    # NaN (a ray that left the map) becomes an index outside it: casting NaN to an integer
    # gives a different answer on x86 and ARM.
    r = np.nan_to_num(np.asarray(r, dtype=np.float64), nan=-1.0)
    c = np.nan_to_num(np.asarray(c, dtype=np.float64), nan=-1.0)
    rows, cols = arr.shape
    r0 = np.floor(r).astype(np.int64)
    c0 = np.floor(c).astype(np.int64)
    valid = (r0 >= 0) & (c0 >= 0) & (r0 < rows - 1) & (c0 < cols - 1)
    r0 = np.clip(r0, 0, rows - 2)
    c0 = np.clip(c0, 0, cols - 2)
    fr = r - r0
    fc = c - c0
    v = (
        arr[r0, c0] * (1 - fr) * (1 - fc)
        + arr[r0 + 1, c0] * fr * (1 - fc)
        + arr[r0, c0 + 1] * (1 - fr) * fc
        + arr[r0 + 1, c0 + 1] * fr * fc
    )
    return np.where(valid, v, np.nan)


@dataclass
class GeoGrid:
    data: np.ndarray  # float32 rows x cols
    gsd_m: float  # ground sample distance, metres per pixel
    east0_m: float  # east of the centre of column 0
    north0_m: float  # north of the centre of row 0

    def rc(self, east, north):
        return (self.north0_m - np.asarray(north)) / self.gsd_m, (np.asarray(east) - self.east0_m) / self.gsd_m

    def en(self, r, c):
        return self.east0_m + np.asarray(c) * self.gsd_m, self.north0_m - np.asarray(r) * self.gsd_m

    def sample(self, east, north):
        r, c = self.rc(east, north)
        return bilinear(self.data, r, c)

    def gradient(self, east, north):
        """d(value)/d(east), d(value)/d(north) by central differences."""
        h = self.gsd_m
        de = (self.sample(east + h, north) - self.sample(east - h, north)) / (2 * h)
        dn = (self.sample(east, north + h) - self.sample(east, north - h)) / (2 * h)
        return de, dn

    def window(self, east, north, half_px: int):
        """A (2*half_px+1)^2 sub-array centred on the pixel nearest (east, north), with the
        east/north of its pixel (0, 0); None if it would leave the map."""
        r, c = self.rc(east, north)
        r = round(float(r))
        c = round(float(c))
        r0, c0 = r - half_px, c - half_px
        r1, c1 = r + half_px + 1, c + half_px + 1
        if r0 < 0 or c0 < 0 or r1 > self.data.shape[0] or c1 > self.data.shape[1]:
            return None
        e0, n0 = self.en(r0, c0)
        return self.data[r0:r1, c0:c1], float(e0), float(n0)

    @property
    def bounds(self):
        """(east_min, east_max, north_min, north_max) of pixel centres."""
        rows, cols = self.data.shape
        return self.east0_m, self.east0_m + (cols - 1) * self.gsd_m, self.north0_m - (rows - 1) * self.gsd_m, self.north0_m
