"""Record one flight over real night thermal ground and make a page that plays it back.

The page holds the satellite map, the stitched night ground, the true and estimated paths and
what the camera saw. It contains pictures from the data set, so keep it out of the repository.

  record  fly once with the learned matcher and once without a map, and keep both paths
  page    turn a recording into one HTML file
  unity   write a recording as a folder that S.1sim's night flight replay reads
"""

import argparse
import base64
import io
import json
import os
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from boson_flights import SAT, Sthn, prepare

FRAME_EVERY_S = 2.0


def track(data, fixes):
    lat, lon = (np.array([getattr(f, k) for f in fixes]) for k in ("lat_deg", "lon_deg"))
    e, n, _ = data.frame.to_local(lat, lon)
    return np.column_stack([[f.t for f in fixes], e, n, [f.sigma_h_m for f in fixes]])


def dead_reckoning(data):
    from gpsdenied.estimator import EkfConfig
    from gpsdenied.evaluate import run

    return track(data, run(data, EkfConfig(use_map=False))[0])


def record(a):
    import torch

    from gpsdenied.estimator import EkfConfig
    from gpsdenied.evaluate import run

    data, sat, centre, _ = prepare(a, a.ground, a.seed)
    print("sensors simulated", flush=True)
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        without = pool.submit(dead_reckoning, data)
        torch.set_num_threads(a.threads)
        matcher = Sthn(a.sthn, a.weights, sat, centre, a.sigma)
        fixes, _, _, stats = run(data, EkfConfig(matcher_min_cover=0.85, map_shift_m=a.shift, map_shift_length_m=5000.0), matcher)
        est = track(data, fixes)
        blind = without.result()
    truth = np.column_stack([np.interp(est[:, 0], data.truth_t, data.truth_pos[:, k]) for k in range(3)])
    keep = np.searchsorted(data.frame_t, np.arange(data.frame_t[0], data.frame_t[-1], FRAME_EVERY_S))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(a.out, est=est, blind=blind, truth=truth, frames=data.frames[keep], frame_t=data.frame_t[keep],
                        centre=centre, ground=a.ground, seed=a.seed)
    for name, t in (("map matching", est), ("no map", blind)):
        err = np.hypot(*(t[:, 1:3] - truth[:, :2]).T)
        print(f"{name}: median {np.median(err):.1f} m, 95 % {np.percentile(err, 95):.1f} m, max {err.max():.1f} m", flush=True)
    print(stats)


def jpeg(img: np.ndarray, quality: int) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.fromarray(img).save(b, "JPEG", quality=quality)
    return b.getvalue()


def inline(picture: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(picture).decode()


def pictures(a, z):
    """Where a flight's ground lies, and its pictures as JPEG: satellite, night ground, camera."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    (row, col), truth = z["centre"], z["truth"]
    m = np.load(a.work / f"{z['ground']}.npz")["m"]
    pad, step = 500, 2
    r0, r1 = (int(row - f) for f in (truth[:, 1].max() + pad, truth[:, 1].min() - pad))
    c0, c1 = (int(col + f) for f in (truth[:, 0].min() - pad, truth[:, 0].max() + pad))
    r0, c0, r1, c1 = max(r0, 0), max(c0, 0), min(r1, m.shape[0]), min(c1, m.shape[1])
    size = ((c1 - c0) // step, (r1 - r0) // step)
    sat = Image.open(a.data / SAT).convert("RGB").crop((c0, r0, c1, r1)).resize(size, Image.Resampling.LANCZOS)
    night = m[r0:r1, c0:c1]
    lo, hi = np.percentile(night[night > 0], (1, 99))
    night = (np.clip((night - lo) / (hi - lo), 0, 1) * 255).astype(np.uint8)
    night = np.asarray(Image.fromarray(night).resize(size, Image.Resampling.LANCZOS))
    frames = []
    for f in z["frames"]:
        lo, hi = np.percentile(f, (1, 99))
        frames.append(jpeg((np.clip((f - lo) / (hi - lo), 0, 1) * 255).astype(np.uint8), 75))
    place = {"ground": str(z["ground"]), "seed": int(z["seed"]), "step": step,
             "west": c0 - int(col), "north": int(row) - r0, "w": size[0], "h": size[1]}
    return place, jpeg(np.asarray(sat), 82), jpeg(night, 82), frames


def page(a):
    z = np.load(a.out)
    place, sat, night, frames = pictures(a, z)
    r = lambda x: np.round(x, 1).tolist()
    flight = {
        **place, "t": r(z["est"][:, 0]), "truth": r(z["truth"]), "est": r(z["est"][:, 1:]), "blind": r(z["blind"][:, 1:]),
        "frameT": r(z["frame_t"]), "frames": [inline(f) for f in frames], "sat": inline(sat), "night": inline(night),
    }
    html = (Path(__file__).parent / "flight_view.html").read_text().replace("/*FLIGHT*/null", json.dumps(flight))
    a.html.parent.mkdir(parents=True, exist_ok=True)
    a.html.write_text(html)
    print(a.html, f"{len(html) / 1e6:.1f} MB")


def write_folder(folder: Path, hfov: float, z, t, pics, est=None, blind=None):
    """What S.1sim's night flight view reads. A live flight has no estimates yet."""
    place, sat, night, frames = pics
    folder.mkdir(parents=True, exist_ok=True)
    columns = {"t": t}
    for name, table, keys in (("real", z["truth"], ("East", "North", "Up")), ("est", est, ("East", "North", "Sigma")),
                              ("blind", blind, ("East", "North"))):
        if table is not None:
            columns |= {name + k: table[:, i] for i, k in enumerate(keys)}
    flight = {**place, "hfovDeg": hfov, "frameT": z["frame_t"], **columns}
    text = json.dumps({k: np.round(v, 2).tolist() if isinstance(v, np.ndarray) else v for k, v in flight.items()})
    (folder / "flight.json").write_text(text)
    (folder / "satellite.jpg").write_bytes(sat)
    (folder / "night.jpg").write_bytes(night)
    for i, f in enumerate(frames):
        (folder / f"camera-{i:04d}.jpg").write_bytes(f)
    print(folder, len(frames), "camera pictures", flush=True)


def unity(a):
    z = np.load(a.out)
    write_folder(a.folder, a.hfov, z, z["est"][:, 0], pictures(a, z), z["est"][:, 1:], z["blind"][:, 1:])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["record", "page", "unity"])
    ap.add_argument("ground", nargs="?", default="test1", help="stitched ground, such as test1")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--sthn", type=Path)
    ap.add_argument("--weights", type=Path)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--duration", type=float, default=600)
    ap.add_argument("--agl", type=float, nargs=2, default=(380, 480))
    ap.add_argument("--hfov", type=float, default=75.0)
    ap.add_argument("--sigma", type=float, default=10.0)
    ap.add_argument("--shift", type=float, default=5.0, help="metres, each axis, the map may be out by")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--out", type=Path, default=Path("data/view/flight.npz"))
    ap.add_argument("--html", type=Path, default=Path("data/view/index.html"))
    ap.add_argument("--folder", type=Path, default=Path("data/view/unity"))
    a = ap.parse_args()
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    {"record": record, "page": page, "unity": unity}[a.cmd](a)


if __name__ == "__main__":
    main()
