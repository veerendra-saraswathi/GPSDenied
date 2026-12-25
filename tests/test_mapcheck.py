import sys

import numpy as np
import pytest

from gpsdenied import mapcheck
from gpsdenied.geo import LocalFrame


def points(shift, noise, n=24, seed=1):
    rng = np.random.default_rng(seed)
    f, here = LocalFrame(17.0, 78.0), rng.uniform(-700, 700, (n, 2))
    there = here + shift + rng.normal(0, noise, (n, 2))
    return np.column_stack([*f.to_geodetic(*there.T)[:2], *f.to_geodetic(*here.T)[:2]])


def test_finds_the_shift_and_its_direction():
    r = mapcheck.check(points((8.0, -3.0), 0.0))
    np.testing.assert_allclose(r["shift_m"], (8.0, -3.0), atol=0.01)
    np.testing.assert_allclose(r["corrected_rms_m"], 0.0, atol=0.01)
    assert r["p95_m"] == pytest.approx(np.hypot(8, 3), abs=0.01)


@pytest.mark.parametrize("shift, noise, n, says", [
    ((1.0, 1.0), 0.5, 24, "GOOD ENOUGH AS IT IS"), ((9.0, 0.0), 0.5, 24, "GOOD ENOUGH ONCE SHIFTED"),
    ((9.0, 0.0), 5.0, 24, "NOT GOOD ENOUGH"), ((0.0, 0.0), 0.1, 19, "TOO FEW POINTS")])
def test_verdicts(shift, noise, n, says):
    assert mapcheck.verdict(mapcheck.check(points(shift, noise, n))).startswith(says)


def test_a_point_does_not_correct_itself():
    p = points((0.0, 0.0), 0.0, n=5)
    f = LocalFrame(17.0, 78.0)
    e, n, _ = f.to_local(p[0, 0], p[0, 1])
    p[0, 0], p[0, 1], _ = f.to_geodetic(e + 10.0, n)
    assert mapcheck.check(p)["left"][0, 0] == pytest.approx(10.0, abs=0.01)


def test_reads_a_spreadsheet_file(tmp_path, monkeypatch, capsys):
    file = tmp_path / "points.csv"
    rows = [f"p{i}," + ",".join(f"{v:.9f}" for v in p) for i, p in enumerate(points((2.0, 0.0), 0.0))]
    file.write_text("\ufeffname,map_lat,map_lon,gps_lat,gps_lon\n" + "\n".join(rows), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["mapcheck", str(file)])
    assert mapcheck.main() == 0
    assert "+2.00 m east" in capsys.readouterr().out
