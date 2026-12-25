"""Learned matchers on Boson-nighttime, with the same queries and wrong priors as gpsdenied.realdata.

STHN (Xiao et al., RA-L 2024; code MIT, https://github.com/arplaboratory/STHN) was trained on
other flights of this same dataset, so it has seen this camera and this kind of ground: its
result is a best case, not what to expect somewhere new. XFeat (Apache-2.0) has not.
Both are shown 1536 x 1536 m of map around the prior, the size STHN was trained for.
"""

import argparse
import json
import sys
import time
import types
from pathlib import Path

import numpy as np
import torch

from gpsdenied.realdata import QUERY_PX, Pairs, common_shift, grey, show, summarise

MAP_PX = 1536
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"


def tensor(a):
    return torch.from_numpy(np.ascontiguousarray(a)).to(DEVICE).float() / 255


def solve_on_cpu_if_needed():
    """PyTorch 2.8 for the Jetson needs a newer cuSOLVER than JetPack 6 may have. The matcher solves only
    a few small systems of equations, so where the GPU cannot, the CPU does."""
    try:
        torch.linalg.solve(torch.eye(8, device=DEVICE), torch.ones(8, 1, device=DEVICE))
    except RuntimeError as e:
        print("equations solved on the CPU:", str(e).splitlines()[0][-90:])
        solve, inv = torch.linalg.solve, torch.linalg.inv
        torch.linalg.solve = lambda a, b: solve(a.cpu(), b.cpu()).to(a.device)
        torch.linalg.inv = torch.inverse = lambda a: inv(a.cpu()).to(a.device)


def load_sthn(code: Path, weights: Path):
    sys.path.insert(0, str(code))
    sys.modules.setdefault("wandb", types.ModuleType("wandb"))  # their training logger, imported but not used here
    from safetensors.torch import load_file
    from STHN_demo import STHN

    solve_on_cpu_if_needed()
    net = STHN(json.loads((weights / "config.json").read_text())["model_config"])
    net.load_state_dict(load_file(weights / "model.safetensors"))
    return net.to(DEVICE).eval()


def sthn(code: Path, weights: Path):
    net = load_sthn(code, weights)

    def match(query, window):
        q = tensor(grey(query))[None, None].expand(1, 3, -1, -1)
        q = torch.nn.functional.interpolate(q, size=256, mode="bilinear", antialias=True)
        shift = net(tensor(window).permute(2, 0, 1)[None], q)[0].cpu().numpy()  # (x or y, corner row, corner col)
        x, y = (shift.mean((1, 2)) + 128) * MAP_PX / 256  # where the query's centre lands
        side = [np.hypot(*(shift[:, r, 1] - shift[:, r, 0] + (255, 0))) for r in (0, 1)]
        return y - QUERY_PX / 2, x - QUERY_PX / 2, 0.0, -abs(float(np.mean(side)) / (256 / 3) - 1)  # doubt = wrong scale

    return match


def xfeat():
    net = torch.hub.load("verlab/accelerated_features", "XFeat", pretrained=True, top_k=4096, trust_repo=True)

    def match(query, window):
        a, b = (tensor(grey(x))[None, None] for x in (query, window))
        p, q = net.match_xfeat(a, b, top_k=4096)
        best, votes = common_shift(np.asarray(q) - np.asarray(p), MAP_PX)
        return best[1], best[0], 0.0, float(votes)

    return match


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("queries", type=Path)
    ap.add_argument("satellite", type=Path)
    ap.add_argument("--sthn", type=Path, help="checkout of the STHN repository")
    ap.add_argument("--weights", type=Path, nargs="*", default=[])
    ap.add_argument("--xfeat", action="store_true")
    ap.add_argument("--search", type=int, default=512)
    ap.add_argument("--count", type=int, default=1000)
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1), metavar=("K", "N"), help="do every Nth picture, from the Kth")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    methods = {f"sthn-{w.name}": sthn(a.sthn, w) for w in a.weights}
    if a.xfeat:
        methods["xfeat"] = xfeat()
    pairs = Pairs(a.queries, a.satellite, a.search, (MAP_PX - QUERY_PX) // 2)
    rows, spent = [], dict.fromkeys(methods, 0.0)
    with torch.inference_mode():
        for i in np.unique(np.linspace(0, len(pairs) - 1, min(a.count, len(pairs))).astype(int))[a.shard[0] :: a.shard[1]]:
            item = pairs.get(int(i))
            if item is None:
                continue
            query, window, truth = item
            for name, match in methods.items():
                t = time.perf_counter()
                r, c, score, distinct = match(query, window)
                spent[name] += time.perf_counter() - t
                rows.append(
                    {"i": int(i), "method": name, "error_m": float(np.hypot(r - truth[0], c - truth[1])), "down_m": float(r - truth[0]), "right_m": float(c - truth[1]), "score": score, "distinct": distinct}
                )
    summary = summarise(rows)
    show(summary)
    for name, s in spent.items():
        print(f"{name}: {1000 * s / max(1, len(rows) // len(methods)):.0f} ms a match")
    if a.json:
        a.json.write_text(json.dumps({"search_m": a.search, "queries": a.queries.name, "summary": summary, "rows": rows}) + "\n")


if __name__ == "__main__":
    main()
