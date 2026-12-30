"""How far is a satellite map out of line? Compares points read off the map with the same points surveyed on the ground.

  python -m gpsdenied.mapcheck points.csv

The file has the columns name, map_lat, map_lon, gps_lat, gps_lon, in degrees with at least 7 decimals.
Read the map positions, and save them, before going to the site: docs/night-flight-plan.md.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np

from .geo import LocalFrame

RAW_MARK_M, CORRECTED_MARK_M = 3.0, 1.5  # RMS on each axis, set beforehand in docs/night-flight-plan.md
MIN_POINTS = 20


def check(points: np.ndarray) -> dict:
    """points: one row each of map_lat, map_lon, gps_lat, gps_lon."""
    if len(points) < 2:
        raise ValueError("at least two points are needed")
    frame = LocalFrame(*points[:, 2:].mean(0))
    there, here = (np.column_stack(frame.to_local(points[:, k], points[:, k + 1])[:2]) for k in (0, 2))
    off = there - here  # map minus ground, (east, north)
    n = len(off)
    # Each point corrected by the shift of all the others, so that no point helps to correct itself.
    left = off - (off.sum(0) - off) / (n - 1)
    rms = lambda e: np.sqrt((e**2).mean(0))
    return {
        "points": n, "span_m": np.ptp(here, axis=0), "off": off, "left": left, "shift_m": off.mean(0),
        "rms_m": rms(off), "p95_m": float(np.percentile(np.hypot(*off.T), 95)),
        "corrected_rms_m": rms(left), "corrected_p95_m": float(np.percentile(np.hypot(*left.T), 95)),
    }


def verdict(r: dict) -> str:
    if r["points"] < MIN_POINTS:
        return f"TOO FEW POINTS: {r['points']}, the plan asks for {MIN_POINTS}"
    if r["rms_m"].max() <= RAW_MARK_M:
        return "GOOD ENOUGH AS IT IS"
    if r["corrected_rms_m"].max() <= CORRECTED_MARK_M:
        return "GOOD ENOUGH ONCE SHIFTED by minus the mean"
    return "NOT GOOD ENOUGH: use another map, or correct it piece by piece"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path)
    a = ap.parse_args()
    with a.file.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    r = check(np.array([[float(x[k]) for k in ("map_lat", "map_lon", "gps_lat", "gps_lon")] for x in rows]))
    print("point                 east    north   (map minus ground, m)")
    for x, (e, n) in zip(rows, r["off"]):
        print(f"{x['name']:<18} {e:+7.2f}  {n:+7.2f}")
    print(f"\n{r['points']} points over {r['span_m'][0]:.0f} x {r['span_m'][1]:.0f} m")
    print(f"mean shift         {r['shift_m'][0]:+.2f} m east, {r['shift_m'][1]:+.2f} m north")
    print(f"as it is           RMS {r['rms_m'][0]:.2f} / {r['rms_m'][1]:.2f} m, 95 % within {r['p95_m']:.1f} m")
    print(f"with shift removed RMS {r['corrected_rms_m'][0]:.2f} / {r['corrected_rms_m'][1]:.2f} m, 95 % within {r['corrected_p95_m']:.1f} m")
    print(verdict(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
