import numpy as np
import pytest

from gpsdenied import bench
from gpsdenied.camera import Camera, rot_exp
from gpsdenied.events import ThermalFrame
from gpsdenied.feed import Camera640
from gpsdenied.lens import LENS_MARK_DEG, Lens, Straightener
from gpsdenied.recording import Recording

LENS = Lens(128, 160, 102.0, 64.3, 78.6, (-0.055, -0.025, 0.008))


class OtherLaw(Lens):
    """A lens that the calibration's own formula does not contain."""

    def _bend(self, a):
        return 2 * np.sin(np.asarray(a) / 2), np.cos(np.asarray(a) / 2)


def test_rays_undo_project_and_can_be_saved(tmp_path):
    row, col = np.indices((128, 160)).astype(float)
    np.testing.assert_allclose(LENS.project(LENS.rays(row, col)), (row, col), atol=1e-9)
    LENS.save(tmp_path / "l.json", note=1)
    assert Lens.load(tmp_path / "l.json") == LENS


def test_agrees_with_the_straight_camera_near_the_axis():
    camera = Camera(9, 1.0)
    lens = Lens.guess(9, 9, camera.f_px)
    np.testing.assert_allclose(np.array(lens.project(camera.rays_body())), np.indices((9, 9)), atol=1e-3)


def scene(rays):
    unit = rays / np.linalg.norm(rays, axis=-1, keepdims=True)
    return 8000 + 500 * np.cos(unit @ np.array([9.0, 4.0, 2.0])) + 500 * np.cos(unit @ np.array([-3.0, 11.0, 5.0]))


def test_straightens_a_picture():
    bent = np.round(scene(LENS.rays(*np.indices((128, 160)).astype(float)))).astype(np.uint16)
    camera = Camera(48, 70.0)
    straight = Straightener(LENS, camera)(bent)
    assert straight.dtype == np.uint16
    np.testing.assert_allclose(straight, scene(camera.rays_body()), atol=6)  # of a contrast of 2000


def test_refuses_what_it_cannot_do():
    with pytest.raises(ValueError, match="does not see the whole"):
        Straightener(LENS, Camera(48, 90.0))
    with pytest.raises(ValueError, match="calibrated on"):
        Straightener(LENS, Camera(48, 60.0))(np.zeros((96, 96), np.uint16))


def test_the_camera_feed_can_straighten(tmp_path):
    feed = Camera640(tmp_path / "pictures", straighten=Straightener(LENS, Camera(48, 70.0)))
    small = feed(ThermalFrame(0.0, np.full((128, 160), 7000, np.uint16)))
    assert small.counts.shape == (48, 48) and (small.counts == 7000).all()


@pytest.fixture(scope="module")
def wide(tmp_path_factory):
    path, true = tmp_path_factory.mktemp("lens") / "w", OtherLaw(128, 160, 102.0, 62.6, 80.9)
    bench.simulate(path, seed=41, duration_s=45.0, lens=true, angle_deg=(2.0, -1.5, 1.0))
    rec = Recording(path)
    return true, rec, *bench.find_lens(rec, 105.0, most=150)


def test_finds_an_unknown_lens_from_the_turning_rig(wide):
    true, rec, lens, how = wide
    d = bench.check(rec, bench.STRAIGHT_DEG, lens)["delays"]["camera"]
    assert how["halves_apart_deg"] < LENS_MARK_DEG
    assert d["delay_s"] == pytest.approx(0.059, abs=0.001) and d["lens_ratio"] == pytest.approx(1, abs=0.002)
    row, col = np.indices((128, 160)).astype(float)
    used = abs(col - 79.5) < 64
    # What counts is where a pixel looks in the motion sensor's axes, so lens and angle together.
    apart = true.rays(row, col) @ rot_exp(np.radians((2.0, -1.5, 1.0))) - lens.rays(row, col) @ rot_exp(np.radians(d["angle_deg"]))
    assert np.degrees(np.linalg.norm(apart, axis=-1))[used].max() < LENS_MARK_DEG / 2


def test_a_bent_picture_taken_for_a_straight_one_fails(wide):
    r = bench.check(wide[1], 73.0)
    assert not all(ok for name, ok, _ in bench.judge(r, None) if name in ("lens angle", "camera angle")) or r["problems"]
