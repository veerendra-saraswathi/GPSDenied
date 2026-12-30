"""Hands a flight over from another program, at the times its sensors measured it.

`play` runs in a program of its own and sends each sample when it is due. `Feed` receives them
beside the estimator, as a driver would. Both read the same clock of the same machine, so the
time a sample spends on the way counts as lateness. A camera cannot wait: a picture that could not
be sent within `hold_s` is lost, and counted.

Pictures may come at a camera core's full size and rate. `Camera640` then writes every one of them
to disk and makes the smaller, slower ones the estimator uses.
"""

from __future__ import annotations

import queue
import socket
import struct
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path

import numpy as np

from .events import AltimeterSample, BaroSample, Event, ImuSample, ThermalFrame
from .lens import Straightener
from .live import Clock

HEAD = struct.Struct("<cdHH")  # kind, time, rows and columns of float64, or of uint16 for a picture


class SharedClock(Clock):
    """Flight time as the sending program started it; receiving does not start it again."""

    def __init__(self, t0: float, wall0: float):
        super().__init__()
        self.t0, self.wall0 = t0, wall0

    def start(self, t: float) -> None:
        pass


def _send(sock: socket.socket, kind: bytes, t: float, values) -> None:
    a = np.atleast_2d(np.asarray(values, "<u2" if kind == b"F" else "<f8"))
    sock.sendall(HEAD.pack(kind, t, *a.shape))
    sock.sendall(a.tobytes())


def play(sock: socket.socket, events: Iterable[Event], hold_s: float = 0.4) -> int:
    """Send a flight at the speed it was flown. Returns how many pictures were lost."""
    clock, lost = Clock(), 0
    for k, e in enumerate(events):
        if k == 0:
            clock.start(e.t)
            _send(sock, b"S", e.t, clock.wall0)
        clock.wait_until(e.t)
        match e:
            case ImuSample():
                _send(sock, b"I", e.t, [e.accel_b, e.gyro_b, e.rpy_ahrs])
            case BaroSample():
                _send(sock, b"B", e.t, e.alt_m)
            case AltimeterSample():
                _send(sock, b"A", e.t, e.range_m)
            case ThermalFrame():
                if clock.now() - e.t > hold_s:
                    lost += 1
                else:
                    _send(sock, b"F", e.t, e.counts)
    _send(sock, b"E", 0.0, lost)
    return lost


class Camera640:
    """Records every full-size picture, and halves its middle square for the estimator.

    The recording starts again from the beginning at `keep_bytes`: the disk does the work of a
    whole flight without having to hold it. With `straighten` (lens.py), a wide lens's bent picture is made straight instead of halved."""

    def __init__(self, record: Path, frame_hz: float = 5.0, keep_bytes: int = 4_000_000_000, straighten: Straightener | None = None):
        self.straighten = straighten
        self.file, self.period, self.keep = record.open("wb"), 1.0 / frame_hz, keep_bytes
        self.next, self.recorded = -np.inf, 0

    def __call__(self, f: ThermalFrame) -> ThermalFrame | None:
        if self.file.tell() + f.counts.nbytes > self.keep:
            self.file.seek(0)
        self.file.write(f.counts.data)
        self.recorded += 1
        if f.t < self.next - 1e-6:
            return None
        self.next = (self.next if f.t - self.next < self.period else f.t) + self.period
        if self.straighten is not None:
            return ThermalFrame(f.t, self.straighten(f.counts))
        rows, cols = f.counts.shape
        side = (cols - rows) // 2
        middle = f.counts[:, side : side + rows].reshape(rows // 2, 2, rows // 2, 2)
        return ThermalFrame(f.t, np.round(middle.mean((1, 3))).astype(np.uint16))


class Feed:
    """The receiving end. `clock` is the sender's; `lost` is known once the events have run out."""

    def __init__(self, sock: socket.socket, camera: Camera640 | None = None):
        self.sock, self.camera, self.lost, self.pictures = sock, camera, 0, 0
        kind, t, start = self._receive()
        if kind != b"S":
            raise ValueError("the flight did not begin with its clock")
        self.clock = SharedClock(t, float(start[0, 0]))
        # When this is full the sender has to wait, and then loses pictures, as a camera would.
        self.waiting: queue.Queue = queue.Queue(maxsize=64)
        threading.Thread(target=self._fill, daemon=True).start()

    def events(self) -> Iterator[Event]:
        while (e := self.waiting.get()) is not None:
            if isinstance(e, Exception):
                raise e
            yield e

    def _fill(self) -> None:
        try:
            while (e := self._next()) is not None:
                if isinstance(e, ThermalFrame):
                    self.pictures += 1
                    if self.camera is not None and (e := self.camera(e)) is None:
                        continue
                self.waiting.put(e)
            self.waiting.put(None)
        except Exception as error:  # noqa: BLE001 - raised again where the events are used
            self.waiting.put(error)

    def _next(self) -> Event | None:
        kind, t, a = self._receive()
        if kind == b"I":
            return ImuSample(t, *a)
        if kind == b"B":
            return BaroSample(t, float(a[0, 0]))
        if kind == b"A":
            return AltimeterSample(t, float(a[0, 0]))
        if kind == b"F":
            return ThermalFrame(t, a)
        self.lost = int(a[0, 0])
        return None

    def _receive(self) -> tuple[bytes, float, np.ndarray]:
        kind, t, rows, cols = HEAD.unpack(self._exactly(HEAD.size))
        kind_of = np.dtype("<u2" if kind == b"F" else "<f8")
        return kind, t, np.frombuffer(self._exactly(rows * cols * kind_of.itemsize), kind_of).reshape(rows, cols)

    def _exactly(self, n: int) -> bytearray:
        out = bytearray(n)
        view, got = memoryview(out), 0
        while got < n:
            k = self.sock.recv_into(view[got:])
            if k == 0:
                raise ConnectionError("the flight stopped before its end")
            got += k
        return out
