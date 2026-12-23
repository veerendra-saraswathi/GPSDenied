"""A flight played from elsewhere arrives whole, on the sender's clock, and lost pictures are counted."""

import dataclasses
import itertools
import socket
import threading
import time

import numpy as np
import pytest

from gpsdenied.events import ThermalFrame
from gpsdenied.feed import Camera640, Feed, play


def over_a_socket(events, camera=None, use=lambda feed: list(feed.events()), **play_options):
    a, b = socket.socketpair()
    with a, b:
        sender = threading.Thread(target=play, args=(a, events), kwargs=play_options)
        sender.start()
        feed = Feed(b, camera)
        got = use(feed)
        sender.join()
    return feed, got


def test_a_flight_arrives_as_it_was_sent(flight):
    sent = list(itertools.takewhile(lambda e: e.t < 1.0, flight.events()))
    late = []

    def use(feed):
        out = []
        for e in feed.events():
            late.append(feed.clock.now() - e.t)
            out.append(e)
        return out

    feed, got = over_a_socket(sent, use=use)
    assert feed.lost == 0 and len(got) == len(sent)
    for x, y in zip(sent, got):
        assert type(x) is type(y)
        for f in dataclasses.fields(x):
            np.testing.assert_array_equal(getattr(x, f.name), getattr(y, f.name))
    assert min(late) >= 0  # nothing comes before it was measured
    assert np.median(late) < 0.05


def test_full_size_pictures_are_recorded_and_made_smaller(tmp_path):
    rng = np.random.default_rng(1)
    raw = [ThermalFrame(k / 30, rng.integers(0, 16383, (512, 640), np.uint16)) for k in range(31)]
    camera = Camera640(tmp_path / "raw", keep_bytes=10 * raw[0].counts.nbytes)
    feed, got = over_a_socket(raw, camera)
    assert (feed.lost, feed.pictures, camera.recorded) == (0, 31, 31)
    assert [round(e.t, 3) for e in got] == [0, 0.2, 0.4, 0.6, 0.8, 1.0]
    assert got[0].counts.shape == (256, 256)
    assert abs(got[0].counts[0, 0] - raw[0].counts[:2, 64:66].mean()) <= 0.5
    camera.file.flush()
    assert (tmp_path / "raw").stat().st_size == 10 * raw[0].counts.nbytes  # it began again, twice
    np.testing.assert_array_equal(np.fromfile(tmp_path / "raw", "<u2", 512 * 640), raw[30].counts.ravel())


def test_a_receiver_that_falls_behind_loses_pictures():
    raw = [ThermalFrame(k / 200, np.zeros((512, 640), np.uint16)) for k in range(200)]

    def slowly(feed):
        return [time.sleep(0.02) for _ in feed.events()]

    feed, got = over_a_socket(raw, use=slowly, hold_s=0.05)
    assert feed.lost > 0 and feed.lost + feed.pictures == 200 and len(got) == feed.pictures


def test_a_flight_cut_short_is_an_error(flight):
    a, b = socket.socketpair()
    with a, b:
        play(a, itertools.islice(flight.events(), 3))  # no picture yet: nobody is reading
        whole = b.recv(100_000)
    c, d = socket.socketpair()
    with d:
        with c:
            c.sendall(whole[:-10])
        with pytest.raises(ConnectionError):
            list(Feed(d).events())
