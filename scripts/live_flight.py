"""Fly over real night thermal ground live: the sensors are simulated beforehand, then played at
the speed of flight, and each fix is sent out over UDP as it is computed.

Before take-off it writes the folder that S.1sim's night flight view reads: the ground pictures, the
camera pictures and the real path, which only the display sees. The fixes reach the display over UDP.
"""

import argparse
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # must be set before numpy loads

import numpy as np
from boson_flights import Sthn, prepare
from flight_view import FRAME_EVERY_S, pictures, write_folder


def report(data, est, done) -> dict:
    from gpsdenied.evaluate import horizontal_errors

    err = horizontal_errors(data, done.fixes)
    lag = np.array(est.match_lag_s or [np.nan])
    return {
        **done.summary(),
        "p50_m": float(np.median(err)), "p95_m": float(np.percentile(err, 95)), "max_m": float(err.max()),
        "within_claimed": float(np.mean(err <= 2.448 * np.array([f.sigma_h_m for f in done.fixes]))),
        "matches": len(est.match_lag_s), "match_lag_p50_s": float(np.median(lag)), "match_lag_p95_s": float(np.percentile(lag, 95)),
        "match_lag_max_s": float(lag.max()), "stats": est.stats,
    }


def main():
    import torch

    from gpsdenied.estimator import EkfConfig, ThermalInertialEkf
    from gpsdenied.live import Clock, UdpSender, fly_live

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ground", nargs="?", default="test1", help="stitched ground, such as test1")
    ap.add_argument("--data", type=Path, default=Path("data/boson"))
    ap.add_argument("--work", type=Path, default=Path("data/boson/work"))
    ap.add_argument("--sthn", type=Path, default=Path("data/boson/STHN"))
    ap.add_argument("--weights", type=Path, default=Path("data/boson/models/two-stages"))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--duration", type=float, default=1800)
    ap.add_argument("--agl", type=float, nargs=2, default=(380, 480))
    ap.add_argument("--hfov", type=float, default=75.0)
    ap.add_argument("--sigma", type=float, default=10.0)
    ap.add_argument("--shift", type=float, default=5.0, help="metres, each axis, the map may be out by")
    ap.add_argument("--threads", type=int, default=4, help="for the matcher")
    ap.add_argument("--to", default="127.0.0.1:47810", metavar="HOST:PORT")
    ap.add_argument("--folder", type=Path, default=Path("data/view/live"))
    ap.add_argument("--app", type=Path, help="S.1sim's SamanvayaNightReplay.app, to open before take-off")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()

    data, sat, centre, _ = prepare(a, a.ground, a.seed)
    t = np.arange(data.imu_t[0], data.imu_t[-1], 0.1)
    truth = np.column_stack([np.interp(t, data.truth_t, data.truth_pos[:, k]) for k in range(3)])
    keep = np.searchsorted(data.frame_t, np.arange(data.frame_t[0], data.frame_t[-1], FRAME_EVERY_S))
    z = {"ground": a.ground, "seed": a.seed, "centre": centre, "truth": truth, "frames": data.frames[keep], "frame_t": data.frame_t[keep]}
    write_folder(a.folder, a.hfov, z, t, pictures(a, z))

    torch.set_num_threads(a.threads)
    matcher = Sthn(a.sthn, a.weights, sat, centre, a.sigma)
    for _ in range(3):  # the first matches are slow; do them on the ground
        matcher.match(np.zeros((matcher.px, matcher.px), np.float32), *truth[0, :2])
    if a.app:
        subprocess.run(["open", "-n", a.app, "--args", "-live", "-flight", a.folder.resolve()], check=True)
        time.sleep(12)  # for the display to load its pictures
    print("flying", flush=True)
    host, port = a.to.rsplit(":", 1)
    with ThreadPoolExecutor(1) as pool:
        config = EkfConfig(map_shift_m=a.shift, map_shift_length_m=5000.0)
        est = ThermalInertialEkf(data.camera_model, data.reference_grid, data.dem_grid, data.frame, data.initial_state, config, matcher, pool)
        done = fly_live(est, data.events(), Clock(), UdpSender(host, int(port), data.frame))
    out = {"ground": a.ground, "seed": a.seed, "duration_s": a.duration, "threads": a.threads, **report(data, est, done)}
    text = json.dumps({k: round(v, 3) if isinstance(v, float) else v for k, v in out.items()}, indent=1)
    print(text)
    if a.json:
        a.json.write_text(text + "\n")


if __name__ == "__main__":
    main()
