import numpy as np
import pytest

from gpsdenied.events import ImuSample, ThermalFrame
from gpsdenied.recording import FRAME, IMU, RTK, Recorder, Recording, parse_gga, read, record_gnss


@pytest.fixture
def flight(tmp_path):
    path = tmp_path / "a.gdrec"
    with Recorder(path) as rec:
        for k in range(20):
            rec.write(IMU, np.arange(9.0) + k, k * 0.01, k * 10_000_000)
        rec.write(FRAME, np.arange(12, dtype=np.uint16).reshape(3, 4), 0.05, 55_000_000)
        rec.write(RTK, [17.0, 78.0, 500.0, 4], 0.1, 60_000_000)
    assert rec.lost == 0
    return path


def test_reads_back_what_was_written_and_keeps_the_rtk_from_the_estimator(flight):
    r = Recording(flight)
    assert r.damaged_bytes == 0
    np.testing.assert_array_equal(r.values[IMU][3], np.arange(9.0) + 3)
    np.testing.assert_allclose(r.sensor[IMU], np.arange(20) * 0.01)
    events = list(r.events(r.host))
    assert [e.t for e in events] == sorted(e.t for e in events)
    assert {type(e) for e in events} == {ImuSample, ThermalFrame}
    picture = next(e for e in events if isinstance(e, ThermalFrame))
    np.testing.assert_array_equal(picture.counts, np.arange(12).reshape(3, 4))


def test_a_power_cut_or_a_bad_stretch_costs_only_itself(flight):
    whole = flight.read_bytes()
    flight.write_bytes(whole[:-5])  # cut off in the last sample
    assert [len(v) for v in Recording(flight).values.values()] == [20, 1]
    size = (len(whole) - (25 + 28 + 4) - (25 + 32 + 4)) // 20
    bad = bytearray(whole)
    bad[5 * size + 40] ^= 0xFF
    flight.write_bytes(bad)
    r = Recording(flight)
    assert len(r.values[IMU]) == 19 and len(r.values[RTK]) == 1 and r.damaged_bytes == size


def test_never_overwrites_a_flight(flight):
    with pytest.raises(FileExistsError):
        Recorder(flight)


def test_an_empty_file_has_nothing_in_it(tmp_path):
    (tmp_path / "e").touch()
    assert list(read(tmp_path / "e")) == []


def gga(body):
    total = 0
    for c in body.encode():
        total ^= c
    return f"${body}*{total:02X}\r\n".encode()


GOOD = gga("GNGGA,235959.80,1730.0000,N,07815.0000,E,4,20,0.6,350.10,M,-50.10,M,1.0,0001")


def test_reads_an_rtk_receiver(tmp_path):
    utc, (lat, lon, h, quality) = parse_gga(GOOD)
    assert utc == pytest.approx(86399.8) and quality == 4
    assert (lat, lon, h) == pytest.approx((17.5, 78.25, 300.0))
    assert parse_gga(GOOD.replace(b"1730", b"1731")) is None  # checksum
    assert parse_gga(gga("GNGGA,120000.00,,,,,0,00,,,M,,M,,")) is None  # no position
    assert parse_gga(gga("GNRMC,120000.00,A")) is None and parse_gga(b"\xff\x00 half a li") is None
    with Recorder(tmp_path / "g") as rec:
        record_gnss([GOOD, b"noise\r\n", GOOD], rec)
    assert len(Recording(tmp_path / "g").values[RTK]) == 2
