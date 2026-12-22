import json

import numpy as np
import pytest

from gpsdenied.realdata import Pairs, common_shift, main
from gpsdenied.synthetic import make_scene

h5py = pytest.importorskip("h5py")
Image = pytest.importorskip("PIL.Image")


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    """A made-up satellite image, and thermal crops of it with contrast reversed, in the real layout."""
    d = tmp_path_factory.mktemp("real")
    _, ref, world = make_scene(1600, 1.0, 5)
    lo, hi = np.percentile(ref.data, [0.5, 99.5])

    def to8(a):
        return (np.clip((a - lo) / (hi - lo), 0, 1) * 255).astype(np.uint8)

    Image.fromarray(np.repeat(to8(ref.data)[..., None], 3, 2)).save(d / "sat.png")
    night = 255 - to8(world.data)
    rng = np.random.default_rng(0)
    centres = rng.integers(400, 1200, (6, 2))
    with h5py.File(d / "q.h5", "w") as f:
        f["image_name"] = [f"@{r}@{c}".encode() for r, c in centres]
        f["image_data"] = np.stack([night[r - 256 : r + 256, c - 256 : c + 256] for r, c in centres])
    return d


def test_edges_match_where_contrast_is_reversed_and_plain_correlation_does_not(files):
    out = files / "out.json"
    main([str(files / "q.h5"), str(files / "sat.png"), "--search", "100", "--jobs", "1", "--json", str(out)])
    s = {x["method"]: x for x in json.loads(out.read_text())["summary"]}
    assert s["edges-512m"]["n"] == 6
    assert s["edges-512m"]["median_m"] < 5
    assert s["edges-512m"]["within_10m"] == 1.0
    assert s["current-512m"]["within_10m"] < 0.5


def test_wider_window_keeps_the_same_truth(files):
    """Learned matchers see more map; the query must still sit exactly where `get` says."""
    near = Pairs(files / "q.h5", files / "sat.png", 60)
    wide = Pairs(files / "q.h5", files / "sat.png", 60, 140)
    _, w, t = near.get(0)
    _, w2, t2 = wide.get(0)
    assert (w[t[0] : t[0] + 512, t[1] : t[1] + 512] == w2[t2[0] : t2[0] + 512, t2[1] : t2[1] + 512]).all()


def test_common_shift_ignores_outliers():
    rng = np.random.default_rng(0)
    d = np.concatenate([rng.normal((37, -90), 1.5, (40, 2)), rng.uniform(-500, 500, (200, 2))])
    best, votes = common_shift(d, 512)
    assert np.hypot(*(best - (37, -90))) < 2 and votes >= 38
    assert common_shift(np.zeros((0, 2)), 512)[1] == 0
