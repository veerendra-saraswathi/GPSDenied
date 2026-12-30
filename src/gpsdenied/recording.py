"""Records every sensor to one file as it arrives, and reads it back.

Each sample is kept with two times: the computer's, taken the moment it arrived, and the sensor's own
if it sends one. Nothing is corrected while recording; `bench.py` works out the delays afterwards.
The file is only ever added to, and each sample carries a checksum, so a power cut costs the last second or so
and a damaged stretch costs only itself.

The RTK positions are in the same file but are never among the `events` an estimator gets.
"""

from __future__ import annotations

import os
import queue
import struct
import threading
import time
import zlib
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Self

import numpy as np

from .events import AltimeterSample, BaroSample, Event, ImuSample, ThermalFrame

IMU, BARO, ALTIMETER, FRAME, RTK = b"I", b"B", b"A", b"F", b"G"
NAMES = {IMU: "motion sensor", BARO: "barometer", ALTIMETER: "altimeter", FRAME: "camera", RTK: "RTK"}
MAGIC = b"\xa5GD1"
HEAD = struct.Struct("<4scqdI")  # magic, kind, computer time (ns), sensor time (s, NaN if none), bytes that follow
CRC = struct.Struct("<I")  # after the payload, over head and payload
MAX_BYTES = 64_000_000
RTK_FIXED = 4  # GGA quality; anything else is not good to centimetres


def pack(kind: bytes, values) -> bytes:
    """Payload: numbers as float64; a picture as its rows and columns, then uint16 counts."""
    if kind == FRAME:
        a = np.asarray(values, "<u2")
        return struct.pack("<HH", *a.shape) + a.tobytes()
    return np.asarray(values, "<f8").tobytes()


def unpack(kind: bytes, data: bytes) -> np.ndarray:
    if kind == FRAME:
        return np.frombuffer(data, "<u2", offset=4).reshape(struct.unpack_from("<HH", data))
    return np.frombuffer(data, "<f8")


class Recorder:
    """One per flight. Any number of threads, one per sensor, call `write`.

    A thread of its own does the disk work, so a slow disk does not make samples look late. If the disk falls so far behind
    that `waiting` samples pile up, samples are dropped and counted in `lost`."""

    def __init__(self, path: Path, waiting: int = 5000, sync_s: float = 1.0):
        self.file = Path(path).open("xb")  # noqa: SIM115 - closed in close(); never overwrites a flight
        self.queue: queue.Queue = queue.Queue(waiting)
        self.lost, self.sync_s, self.error = 0, sync_s, None
        self.thread = threading.Thread(target=self._run)
        self.thread.start()

    def write(self, kind: bytes, values, t_sensor: float = float("nan"), t_host_ns: int | None = None) -> None:
        now = time.monotonic_ns() if t_host_ns is None else t_host_ns
        if self.error is not None:
            raise self.error
        try:
            self.queue.put_nowait((kind, now, t_sensor, values))
        except queue.Full:
            self.lost += 1

    def _run(self) -> None:
        synced = time.monotonic()
        try:
            while (item := self.queue.get()) is not None:
                kind, now, t_sensor, values = item
                data = pack(kind, values)
                head = HEAD.pack(MAGIC, kind, now, t_sensor, len(data))
                self.file.write(head + data + CRC.pack(zlib.crc32(data, zlib.crc32(head))))
                if time.monotonic() - synced > self.sync_s:
                    self._sync()
                    synced = time.monotonic()
            self._sync()
        except Exception as error:  # noqa: BLE001 - raised again in write and close
            self.error = error

    def _sync(self) -> None:
        self.file.flush()
        os.fsync(self.file.fileno())

    def close(self) -> None:
        while self.thread.is_alive():
            try:
                self.queue.put(None, timeout=0.5)
                break
            except queue.Full:
                pass
        self.thread.join()
        self.file.close()
        if self.error is not None:
            raise self.error

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_) -> None:
        self.close()


def read(path: Path) -> Iterator[tuple[bytes, float, float, np.ndarray] | int]:
    """Each sample as (kind, computer time in s, sensor time, values). A damaged stretch comes as its length in bytes."""
    data = np.memmap(path, np.uint8, "r") if Path(path).stat().st_size else np.empty(0, np.uint8)
    at, n = 0, len(data)
    while at < n:
        end = -1
        if at + HEAD.size + CRC.size <= n:
            head = data[at : at + HEAD.size].tobytes()
            magic, kind, host, sensor, size = HEAD.unpack(head)
            if magic == MAGIC and size <= MAX_BYTES and at + HEAD.size + size + CRC.size <= n:
                body = data[at + HEAD.size : at + HEAD.size + size].tobytes()
                end = at + HEAD.size + size + CRC.size
                if CRC.unpack(data[end - CRC.size : end].tobytes())[0] != zlib.crc32(body, zlib.crc32(head)):
                    end = -1
        if end > 0:
            yield kind, host * 1e-9, sensor, unpack(kind, body)
            at = end
        else:
            following = _find(data, at + 1)
            yield following - at
            at = following


def _find(data: np.ndarray, start: int, step: int = 1 << 20) -> int:
    for a in range(start, len(data), step):
        k = data[a : a + step + len(MAGIC) - 1].tobytes().find(MAGIC)
        if k >= 0:
            return a + k
    return len(data)


class Recording:
    """A whole recording in memory: for each kind of sample its times and values."""

    def __init__(self, path: Path):
        got: dict[bytes, list] = {}
        self.damaged_bytes = 0
        for s in read(path):
            if isinstance(s, int):
                self.damaged_bytes += s
            else:
                got.setdefault(s[0], []).append(s[1:])
        self.host = {k: np.array([s[0] for s in v]) for k, v in got.items()}
        self.sensor = {k: np.array([s[1] for s in v]) for k, v in got.items()}
        self.values = {k: np.array([s[2] for s in v]) for k, v in got.items()}

    def events(self, times: dict[bytes, np.ndarray]) -> Iterator[Event]:
        """What the estimator may see, at the given corrected times. The RTK positions are not among it."""
        make = {IMU: lambda t, v: ImuSample(t, v[0:3], v[3:6], v[6:9]), BARO: lambda t, v: BaroSample(t, float(v[0])),
                ALTIMETER: lambda t, v: AltimeterSample(t, float(v[0])), FRAME: ThermalFrame}
        order = sorted((float(t), rank, kind, i) for rank, kind in enumerate(make) if kind in self.values
                       for i, t in enumerate(times[kind]))
        for t, _, kind, i in order:
            yield make[kind](t, self.values[kind][i])


def parse_gga(line: bytes) -> tuple[float, list[float]] | None:
    """A GNSS receiver's GGA sentence as (UTC second of the day, [lat, lon, ellipsoidal height, quality]).
    None for any other sentence, a bad checksum, or no position."""
    body, star, check = line.strip().partition(b"*")
    if not star or not body.startswith(b"$") or body[3:6] != b"GGA":
        return None
    total = 0
    for c in body[1:]:
        total ^= c
    try:
        if int(check[:2], 16) != total:
            return None
        f = body.decode("ascii").split(",")
        if int(f[6]) == 0:
            return None
        utc = int(f[1][:2]) * 3600 + int(f[1][2:4]) * 60 + float(f[1][4:])
        lat = (int(f[2][:2]) + float(f[2][2:]) / 60) * (-1 if f[3] == "S" else 1)
        lon = (int(f[4][:3]) + float(f[4][3:]) / 60) * (-1 if f[5] == "W" else 1)
        return utc, [lat, lon, float(f[9]) + float(f[11]), float(f[6])]
    except (ValueError, IndexError):
        return None


def record_gnss(lines: Iterable[bytes], recorder: Recorder) -> None:
    """Driver for any RTK receiver that sends NMEA: `lines` is its serial port, opened to read line by line."""
    for line in lines:
        now = time.monotonic_ns()
        if (got := parse_gga(line)) is not None:
            recorder.write(RTK, got[1], got[0], now)
