"""Flights made beforehand, then flown live with the sensors played from a program of their own.

  make   simulate a flight over real thermal ground and keep it on disk; again to add a camera's
         full-size 640 x 512 pictures at --raw-hz
  check  read a flight back whole and compare it with what was written
  fly    live; with --raw-hz from the full-size pictures, recording them all on the way.
         --flat-out: as fast as it will go, the filter waiting for each match
  table  the week's results against the marks set in docs/jetson-week.md
  play   started by fly: the sensors
"""

import argparse
import dataclasses
import hashlib
import json
import math
import os
import re
import resource
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing import get_context
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # must be set before numpy loads

import numpy as np
from boson_flights import SAT, Sthn, scene

from gpsdenied.camera import Camera, render
from gpsdenied.dataset import Dataset
from gpsdenied.simulate import SimConfig, simulate

HFOV = 75.0  # of the square picture the estimator uses
RAW_ROWS, RAW_COLS = 512, 640


# --- on disk ------------------------------------------------------------------------------


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _digest(f)


def _digest(f) -> str:  # Python 3.10, which the board has
    h = hashlib.sha256()
    while block := f.read(1 << 22):
        h.update(block)
    return h.hexdigest()


def load(folder: Path, seconds: float | None = None, raw_hz: int = 0) -> tuple[Dataset, tuple[int, int]]:
    """The flight, or its first `seconds`, with its pictures left on disk until they are used."""
    with np.load(folder / "sensors.npz") as z:
        parts = {k: z[k] for k in z.files}
    centre = tuple(map(int, parts.pop("centre")))
    if raw_hz:
        frames = np.load(folder / f"raw{raw_hz}.npy", mmap_mode="r")
        parts.update(frames=frames, frame_t=np.arange(len(frames)) / raw_hz, camera=np.array([RAW_ROWS // 2, HFOV]))
    else:
        parts["frames"] = np.load(folder / "frames.npy", mmap_mode="r")
    if seconds:
        for stream in ("imu", "baro", "altimeter", "frame", "truth"):
            n = np.searchsorted(parts[f"{stream}_t"], seconds, side="right")
            for k in parts:
                if k.startswith(f"{stream}_") or (stream == "frame" and k == "frames"):
                    parts[k] = parts[k][:n]
    return Dataset(**parts), centre


def _picture(k: int) -> None:
    out, grids, truth, hz, seed, camera, fpn = _picture.work
    t = k / hz
    pos = [np.interp(t, truth.t, truth.pos[:, i]) for i in range(3)]
    rpy = [np.interp(t, truth.t, _picture.rpy[:, i]) for i in range(3)]
    edge = (RAW_COLS - RAW_ROWS) // 2
    counts = render(camera, grids[2], grids[0], np.array(pos), np.array(rpy), np.random.default_rng([seed, 7, k]), fpn=fpn)
    out[k] = counts[edge : edge + RAW_ROWS]


def make(a) -> None:
    folder = a.flight
    ground, seed = folder.name.rsplit("-", 1)
    a.work, a.agl, a.hfov, seed = a.data / "work", (380, 480), HFOV, int(seed)
    name = f"raw{a.raw_hz}" if a.raw_hz else "frames"
    sums = json.loads((folder / "sha256.json").read_text()) if (folder / "sha256.json").exists() else {}
    if f"{name}.npy" in sums:
        print(f"{folder} already has {name}")
        return
    if a.raw_hz and "sensors.npz" not in sums:
        raise SystemExit(f"make {folder} without --raw-hz first")
    if not a.raw_hz:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "about.json").write_text(json.dumps({"seconds": a.seconds}))
    else:
        a.seconds = json.loads((folder / "about.json").read_text())["seconds"]
    a.duration = a.seconds
    side = RAW_ROWS * RAW_COLS * a.raw_hz if a.raw_hz else 320 * 320 * 5
    needed = side * 2 * a.seconds
    if shutil.disk_usage(folder).free < needed + 5e9:
        raise SystemExit(f"{folder}: {needed / 1e9:.0f} GB to write, and that would leave less than 5 GB free")
    grids, truth, _, centre = scene(a, ground, seed)
    part = folder / f"{name}.part"
    if a.raw_hz:
        n = int(a.seconds * a.raw_hz)
        out = np.lib.format.open_memmap(part, "w+", np.uint16, (n, RAW_ROWS, RAW_COLS))
        square = (RAW_ROWS / 2) / math.tan(math.radians(HFOV) / 2)
        camera = Camera(RAW_COLS, math.degrees(2 * math.atan(RAW_COLS / 2 / square)))
        fpn = np.random.default_rng([seed, 8]).normal(0, 0.05, (RAW_COLS, RAW_COLS))
        _picture.work, _picture.rpy = (out, grids, truth, a.raw_hz, seed, camera, fpn), np.unwrap(truth.rpy, axis=0)
        # Forked, so that the helpers share the ground instead of each holding a copy.
        with ProcessPoolExecutor(a.jobs, mp_context=get_context("fork")) as pool:
            for k, _ in enumerate(pool.map(_picture, range(n), chunksize=32), 1):
                if k % max(1, n // 10) == 0:
                    print(f"{folder.name} {name}: {k} of {n}", flush=True)
        out.flush()
        del out
    else:
        data = simulate(SimConfig(seed=seed, duration_s=a.seconds), grids, truth, Camera(320, HFOV))
        with part.open("wb") as f:
            np.save(f, data.frames)
        kept = {f.name: getattr(data, f.name) for f in dataclasses.fields(data) if f.name != "frames"}
        np.savez(folder / "sensors.npz", centre=np.array(centre), **kept)
        sums["sensors.npz"] = digest(folder / "sensors.npz")
    part.rename(folder / f"{name}.npy")
    sums[f"{name}.npy"] = digest(folder / f"{name}.npy")
    (folder / "sha256.json").write_text(json.dumps(sums, indent=1) + "\n")
    print(f"{folder}: {name} made, {(folder / f'{name}.npy').stat().st_size / 1e9:.2f} GB", flush=True)


def check(a) -> int:
    sums = json.loads((a.flight / "sha256.json").read_text())
    bad = [f for f, s in sums.items() if digest(a.flight / f) != s]
    print(f"{a.flight}: {len(sums)} files, {'all whole' if not bad else 'DAMAGED: ' + ', '.join(bad)}")
    return 1 if bad else 0


# --- in the air ---------------------------------------------------------------------------


def play(a) -> None:
    from gpsdenied.feed import play as send

    data, _ = load(a.flight, a.seconds, a.raw_hz)
    with socket.create_connection(("127.0.0.1", a.port)) as sock:
        send(sock, data.events())


def fly(a) -> int:
    import torch
    from live_flight import report
    from PIL import Image

    from gpsdenied.estimator import EkfConfig, ThermalInertialEkf
    from gpsdenied.evaluate import evaluate
    from gpsdenied.feed import Camera640, Feed
    from gpsdenied.live import UdpSender, fly_live

    data, centre = load(a.flight, a.seconds, a.raw_hz)
    Image.MAX_IMAGE_PIXELS = None
    sat = np.asarray(Image.open(a.data / SAT).convert("RGB"))
    torch.set_num_threads(a.threads)
    matcher = Sthn(a.data / "STHN", a.data / "models/two-stages", sat, centre, 10.0, half=a.half)
    start = data.truth_pos[0]
    for _ in range(3):  # the first matches are slow; do them on the ground
        matcher.match(np.zeros((matcher.px, matcher.px), np.float32), *start[:2])
    config = EkfConfig(map_shift_m=5.0, map_shift_length_m=5000.0)
    out = {"flight": a.flight.name, "seconds": float(data.imu_t[-1]), "raw_hz": a.raw_hz, "half": a.half}
    if a.flat_out:
        if a.raw_hz:
            raise SystemExit("--flat-out uses the small pictures only")
        out |= {"kind": "flat-out", **evaluate(data, config, matcher).as_dict()}
    else:
        camera = Camera640(a.record) if a.raw_hz else None
        with socket.create_server(("127.0.0.1", 0)) as server, ThreadPoolExecutor(1) as pool:
            cmd = [sys.executable, __file__, "play", str(a.flight), "--port", str(server.getsockname()[1]), "--raw-hz", str(a.raw_hz)]
            sensors = subprocess.Popen(cmd + (["--seconds", str(a.seconds)] if a.seconds else []))
            server.settimeout(120)
            sock, _ = server.accept()
            with sock:
                feed = Feed(sock, camera)
                print("flying", flush=True)
                est = ThermalInertialEkf(data.camera_model, data.reference_grid, data.dem_grid, data.frame, data.initial_state, config, matcher, pool)
                host, port = a.to.rsplit(":", 1)
                done = fly_live(est, feed.events(), feed.clock, UdpSender(host, int(port), data.frame))
            if sensors.wait(30):
                raise SystemExit("the sensors' program failed")
        out |= {"kind": "live", **report(data, est, done), "pictures": feed.pictures, "pictures_lost": feed.lost}
        if camera:
            camera.file.close()
            a.record.unlink()
    out["memory_gb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e9 if sys.platform == "darwin" else 1e6)
    out["gpu_memory_gb"] = torch.cuda.max_memory_allocated() / 1e9 if torch.cuda.is_available() else 0.0
    text = json.dumps({k: round(v, 3) if isinstance(v, float) else v for k, v in out.items()}, indent=1)
    print(text)
    if a.json:
        a.json.write_text(text + "\n")
    return 0


# --- afterwards ---------------------------------------------------------------------------


def board(folder: Path) -> dict:
    """Power, heat, memory and throttling while one run lasted, from what week.sh kept."""
    text = (folder / "tegrastats.txt").read_text() if (folder / "tegrastats.txt").exists() else ""
    watts = [int(x) / 1000 for x in re.findall(r"(?:VDD_IN|VIN_SYS_5V0) (\d+)mW", text)]
    hot = [float(x) for x in re.findall(r"tj@([\d.]+)C", text)]
    ram = [int(x) for x in re.findall(r"RAM (\d+)/", text)]

    def counts(name):
        f = folder / name
        return dict(line.rsplit(" ", 1) for line in f.read_text().splitlines() if " " in line) if f.exists() else {}

    before, after = counts("throttle-before.txt"), counts("throttle-after.txt")
    rose = [k for k, v in after.items() if int(v) > int(before.get(k, 0))]
    first, cooled = {}, set()
    for line in (folder / "cooling.txt").read_text().splitlines() if (folder / "cooling.txt").exists() else []:
        k, v = line.rsplit(" ", 1)
        if int(v) > first.setdefault(k, int(v)):
            cooled.add(k)
    return {
        "watts": np.mean(watts) if watts else np.nan, "hottest": max(hot, default=np.nan),
        "ram_growth_mb": np.median(ram[-30:]) - np.median(ram[len(ram) // 4 : len(ram) // 4 + 30]) if len(ram) > 120 else np.nan,
        "throttled": None if not after and not first else bool(rose or cooled), "by": rose + sorted(cooled),
    }


def table(a) -> int:
    lines, fine = [], True
    for folder in sorted({f.parent for f in a.flight.glob("*/*.json")}):
        b, runs = board(folder), [json.loads(f.read_text()) for f in sorted(folder.glob("*.json"))]
        for r in runs:
            marks = {}
            if r["kind"] == "live":
                marks["on time"] = r["missed"] < r["fixes"] / 1000 and abs(r["rate_hz"] - 10) < 0.01
                marks["no picture lost"] = r["pictures_lost"] == 0
                what = f"late {r['missed']}/{r['fixes']}, 99 % in {r['late_p99_ms']:.0f} ms, lost {r['pictures_lost']}/{r['pictures'] + r['pictures_lost']}"
            else:
                marks["1.43 x real time"] = r["realtime_factor"] >= 1.43
                what = f"{r['realtime_factor']:.2f} x real time"
            marks["no throttling"] = None if b["throttled"] is None else not b["throttled"]
            failed = [k for k, v in marks.items() if v is False]
            unknown = [k for k, v in marks.items() if v is None]
            fine &= not failed and not unknown
            verdict = "FAIL " + ", ".join(failed) if failed else ("NOT KNOWN: " + ", ".join(unknown) if unknown else "pass")
            lines.append(f"{folder.name:<26} {what:<58} p95 {r['p95_m']:5.1f} m  {b['watts']:5.1f} W  {b['hottest']:5.1f} C  "
                         f"RAM {b['ram_growth_mb']:+5.0f} MB  {verdict}" + (f" ({', '.join(b['by'])})" if b["by"] else ""))
        if not (folder / "done").exists():
            fine = False
            lines.append(f"{folder.name:<26} NOT FINISHED")
    for folder in sorted(p for p in a.flight.iterdir() if p.is_dir() and not list(p.glob("*.json"))):
        fine = False
        lines.append(f"{folder.name:<26} NO RESULT")
    print("\n".join(lines) or "no results")
    print("p95 is the position error. It has no mark here: the board does not decide it.")
    return 0 if fine and lines else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["make", "check", "fly", "table", "play"])
    ap.add_argument("flight", type=Path, help="its folder, named by ground and seed, such as data/flights/test1-401; table: the results")
    ap.add_argument("--data", type=Path, default=Path("data/boson"))
    ap.add_argument("--seconds", type=float, help="make: length, default 1800; fly: only the first part")
    ap.add_argument("--raw-hz", type=int, default=0, choices=[0, 9, 30], help="a 640 x 512 camera's full pictures, this many a second")
    ap.add_argument("--jobs", type=int, default=4, help="make: pictures drawn at once")
    ap.add_argument("--flat-out", action="store_true")
    ap.add_argument("--half", action="store_true", help="the matcher in half precision")
    ap.add_argument("--threads", type=int, default=4, help="for the matcher on a CPU")
    ap.add_argument("--to", default="127.0.0.1:47810", metavar="HOST:PORT")
    ap.add_argument("--record", type=Path, default=Path("data/recording.raw"), help="where the full-size pictures go; removed afterwards")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--port", type=int, help="play: where fly is listening")
    a = ap.parse_args()
    if a.cmd == "make" and not a.seconds:
        a.seconds = 1800.0
    return {"make": make, "check": check, "fly": fly, "table": table, "play": play}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
