"""Does the trained matcher give the same answers on this machine, and how long does a match take?

  save   on a machine known to be right: keep the pictures of a short flight and the answers
  check  elsewhere: answer them again, compare, and time it. Fails if any answer differs by 0.5 m
"""

import argparse
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1]))
from boson_flights import SAT, Sthn, prepare


def answers(matcher, asked):
    out, ms = [], []
    for patch, east, north in asked:
        t = time.perf_counter()
        found = matcher.match(patch, east, north)
        ms.append((time.perf_counter() - t) * 1e3)
        out.append((np.nan, np.nan) if found is None else (found.east_m, found.north_m))
    return np.array(out), np.array(ms)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["save", "check"])
    ap.add_argument("--data", type=Path, default=Path("data/boson"))
    ap.add_argument("--file", type=Path, default=Path("data/boson/matcher-reference.npz"))
    ap.add_argument("--half", action="store_true", help="check: with the matcher in half precision")
    a = ap.parse_args()
    a.work, a.duration, a.agl, a.hfov = a.data / "work", 40, (380, 480), 75.0
    code, weights = a.data / "STHN", a.data / "models/two-stages"

    if a.cmd == "save":
        from gpsdenied.estimator import EkfConfig
        from gpsdenied.evaluate import run

        data, sat, centre, _ = prepare(a, "test1", 1)
        matcher, asked = Sthn(code, weights, sat, centre, 10.0), []
        real = matcher.match
        matcher.match = lambda *x: (asked.append(x), real(*x))[1]
        run(data, EkfConfig(map_shift_m=5.0, map_shift_length_m=5000.0), matcher)
        matcher.match = real
        found, _ = answers(matcher, asked)
        np.savez_compressed(a.file, patches=np.array([x[0] for x in asked], np.float32), spots=np.array([x[1:] for x in asked]),
                            found=found, centre=centre)
        print(f"{len(asked)} matches, {np.isfinite(found[:, 0]).sum()} with an answer -> {a.file}")
        return 0

    import torch
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    z = np.load(a.file)
    sat = np.asarray(Image.open(a.data / SAT).convert("RGB"))
    asked = [(p, *s) for p, s in zip(z["patches"], z["spots"])]
    matcher = Sthn(code, weights, sat, tuple(z["centre"]), 10.0, half=a.half)
    answers(matcher, asked[:5])  # the first are slow
    found, ms = answers(matcher, asked)
    same = np.array_equal(np.isfinite(found), np.isfinite(z["found"]))
    off = np.nanmax(np.abs(found - z["found"]))
    print(f"torch {torch.__version__} on {torch.cuda.get_device_name() if torch.cuda.is_available() else 'cpu'}")
    print(f"{len(ms)} matches: {np.median(ms):.0f} ms typical, {np.percentile(ms, 95):.0f} ms for 95 %, {ms.max():.0f} ms at worst")
    ok = same and off < 0.5
    print(f"answers {'agree' if ok else 'DIFFER'}: at most {off:.3f} m apart, same ones refused: {same}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
