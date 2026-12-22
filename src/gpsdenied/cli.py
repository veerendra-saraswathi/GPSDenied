"""gpsdenied simulate | run | live | evaluate"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .dataset import Dataset
from .estimator import EkfConfig, ThermalInertialEkf
from .evaluate import evaluate, run
from .events import PositionFix
from .live import Clock, UdpSender, fly_live
from .simulate import SimConfig, simulate

MODES = {
    "full": EkfConfig(),
    "no-map": EkfConfig(use_map=False),
    "imu-only": EkfConfig(use_map=False, use_vo=False),
}


def _one(job) -> list[dict]:
    cfg, modes = job
    data = simulate(cfg)
    return [{"seed": cfg.seed, "mode": m, **evaluate(data, MODES[m]).as_dict()} for m in modes]


def write_csv(path: Path, fixes: list[PositionFix]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "lat_deg", "lon_deg", "alt_m", "sigma_h_m", "since_absolute_s"])
        w.writerows((f"{f.t:.3f}", f"{f.lat_deg:.8f}", f"{f.lon_deg:.8f}", f"{f.alt_m:.2f}", f"{f.sigma_h_m:.2f}",
                     f"{f.since_absolute_s:.2f}") for f in fixes)
    print(f"{len(fixes)} fixes -> {path}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="gpsdenied", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("simulate", help="write a simulated night flight to an .npz dataset")
    p.add_argument("out", type=Path)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--duration", type=float, default=300)
    p = sub.add_parser("run", help="run the estimator over a dataset; write fixes as CSV")
    p.add_argument("data", type=Path)
    p.add_argument("--out", type=Path, default=Path("fixes.csv"))
    p = sub.add_parser("live", help="play a dataset at the speed it was flown and send each fix over UDP as it is computed")
    p.add_argument("data", type=Path)
    p.add_argument("--to", default="127.0.0.1:47810", metavar="HOST:PORT")
    p.add_argument("--speed", type=float, default=1.0, help="faster than flown, to see how much time is to spare")
    p.add_argument("--out", type=Path, help="also write the fixes as CSV")
    p = sub.add_parser("evaluate", help="simulate flights and score them against 10 m at 10 Hz")
    p.add_argument("--seeds", type=int, nargs="+", default=[201, 202, 203])
    p.add_argument("--duration", type=float, default=1800)
    p.add_argument("--modes", nargs="+", choices=MODES, default=["full"])
    p.add_argument("--blind", type=float, nargs=2, default=(0, 0), metavar=("FROM_S", "FOR_S"), help="camera sees nothing")
    p.add_argument("--map-difference", type=float, default=0.5, metavar="K", help="detail the map lacks, kelvin")
    p.add_argument("--accel-bias", type=float, default=0.03, metavar="MPS2", help="accelerometer bias, 1 sigma")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--json", type=Path)
    a = ap.parse_args(argv)

    if a.cmd == "simulate":
        a.out.parent.mkdir(parents=True, exist_ok=True)
        simulate(SimConfig(seed=a.seed, duration_s=a.duration)).save(a.out)
        return 0
    if a.cmd == "run":
        fixes, *_ = run(Dataset.load(a.data))
        write_csv(a.out, fixes)
        return 0
    if a.cmd == "live":
        data = Dataset.load(a.data)
        host, port = a.to.rsplit(":", 1)
        est = ThermalInertialEkf(data.camera_model, data.reference_grid, data.dem_grid, data.frame, data.initial_state)
        done = fly_live(est, data.events(), Clock(a.speed), UdpSender(host, int(port), data.frame))
        print(json.dumps(done.summary(), indent=1))
        if a.out:
            write_csv(a.out, done.fixes)
        return 0

    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # one core per flight, like for like
    cfgs = [SimConfig(seed=s, duration_s=a.duration, blind_from_s=a.blind[0], blind_for_s=a.blind[1],
                      map_difference_k=a.map_difference,
                      accel_bias=a.accel_bias) for s in a.seeds]
    rows: list[dict] = []
    print("seed mode      range_km  Hz     rms   p50   p95    max   <=10m  claimed95  realtime  result", flush=True)
    with ProcessPoolExecutor(a.jobs) as pool:
        for result in pool.map(_one, [(c, a.modes) for c in cfgs]):
            for r in result:
                rows.append(r)
                print(f"{r['seed']:<4} {r['mode']:<9} {r['range_km']:>7.1f} {r['rate_hz']:>5.1f} {r['rms_m']:>7.1f} "
                      f"{r['p50_m']:>5.1f} {r['p95_m']:>6.1f} {r['max_m']:>6.1f} {r['within_10m']:>6.1%} "
                      f"{r['within_claimed']:>8.1%} {r['realtime_factor']:>8.0f}x  {'PASS' if r['passed'] else 'FAIL'}", flush=True)
    if a.json:
        a.json.write_text(json.dumps(rows, indent=2) + "\n")
    return 0 if all(r["passed"] for r in rows if r["mode"] == "full") else 1


if __name__ == "__main__":
    sys.exit(main())
