import numpy as np
import pytest
from scipy import ndimage

from tests.overlay.conftest import paint_plane
from vector365.overlay.vision.viewtrack import FrameTracker, to_gray

SIZE = 480  # capture size used in these tests (square map area)


def crop(gray, x0, y0, size=SIZE):
    return gray[y0:y0 + size, x0:x0 + size].copy()


def zoomed_crop(gray, cx, cy, scale, size=SIZE):
    """What the map shows when zoomed by `scale` about image point (cx, cy): out(p) = img(c + (p - m)/scale)."""
    m = (size - 1) / 2
    matrix = np.array([1 / scale, 1 / scale])
    offset = np.array([cy - m / scale, cx - m / scale])
    return ndimage.affine_transform(gray, matrix, offset=offset, output_shape=(size, size), order=1)


@pytest.fixture(scope="module")
def gray(minimap):
    return to_gray(minimap)


@pytest.fixture(scope="module")
def tracker():
    return FrameTracker()


def test_identical_frames(gray, tracker):
    a = crop(gray, 300, 250)
    d = tracker.estimate(a, a)
    assert d.ok
    assert (d.scale, d.dx, d.dy) == pytest.approx((1.0, 0.0, 0.0), abs=0.3)


def test_pan(gray, tracker):
    a = crop(gray, 300, 250)
    b = crop(gray, 315, 241)  # camera moved right 15 / up 9, so content moves left 15 / down 9
    d = tracker.estimate(a, b)
    assert d.ok
    assert d.scale == pytest.approx(1.0, abs=0.01)
    assert (d.dx, d.dy) == pytest.approx((-15.0, 9.0), abs=1.0)


@pytest.mark.parametrize("scale", [1.25, 0.8, 1.1])
def test_zoom_about_centre(gray, tracker, scale):
    cx, cy = 540, 490
    a = zoomed_crop(gray, cx, cy, 1.0)
    b = zoomed_crop(gray, cx, cy, scale)
    d = tracker.estimate(a, b)
    assert d.ok
    assert d.scale == pytest.approx(scale, rel=0.02)
    # zoom about the capture centre: the centre pixel stays put
    m = (SIZE - 1) / 2
    assert d.as_similarity().apply((m, m)) == pytest.approx((m, m), abs=2.0)


def test_zoom_and_pan_maps_points_correctly(gray, tracker):
    a = zoomed_crop(gray, 540, 490, 1.0)
    b = zoomed_crop(gray, 560, 470, 1.2)  # zoomed in and moved
    d = tracker.estimate(a, b)
    assert d.ok
    # image point (600, 520) appears in a at p_a and in b at p_b
    m = (SIZE - 1) / 2
    p_a = (600 - 540 + m, 520 - 490 + m)
    p_b = ((600 - 560) * 1.2 + m, (520 - 470) * 1.2 + m)
    assert d.as_similarity().apply(p_a) == pytest.approx(p_b, abs=2.5)


def test_moving_aircraft_do_not_confuse_tracking(minimap, tracker):
    img_a, img_b = minimap.copy(), minimap.copy()
    for i in range(6):
        paint_plane(img_a, 350 + 40 * i, 400)
        paint_plane(img_b, 360 + 40 * i, 410)  # every aircraft moved
    a = crop(to_gray(img_a), 300, 250)
    b = crop(to_gray(img_b), 310, 250)
    d = tracker.estimate(a, b)
    assert (d.scale, d.dx, d.dy) == pytest.approx((1.0, -10.0, 0.0), abs=1.0)


def test_unrelated_frames_are_not_ok(gray, tracker):
    a = crop(gray, 300, 250)
    rng = np.random.default_rng(1)
    b = rng.uniform(0, 255, a.shape)
    assert not tracker.estimate(a, b).ok


def test_featureless_water_is_not_ok(tracker):
    water = np.full((SIZE, SIZE), 90.0)
    assert not tracker.estimate(water, water).ok


@pytest.mark.parametrize("scale", [0.97, 0.95, 1.04])
def test_small_zoom_steps_are_not_read_as_a_pan(gray, scale):
    """Mid-animation frames zoom only a few percent; read as 'no zoom' the error adds up
    over a zoom-out until the tags no longer sit on their aircraft."""
    a = crop(gray, 300, 250)
    b = zoomed_crop(gray, 300 + (SIZE - 1) / 2, 250 + (SIZE - 1) / 2, scale)
    d = FrameTracker().estimate(a, b)
    assert d.ok and d.scale == pytest.approx(scale, abs=0.006)


def test_smooth_zoom_out_adds_up(gray):
    t, total, true = FrameTracker(), 1.0, 1.0
    cx, cy = 300 + (SIZE - 1) / 2 + 200, 250 + (SIZE - 1) / 2 + 200
    prev = zoomed_crop(gray, cx, cy, true)
    for _ in range(12):
        true *= 0.96
        cur = zoomed_crop(gray, cx, cy, true)
        d = t.estimate(prev, cur)
        assert d.ok
        total, prev = total * d.scale, cur
    assert total == pytest.approx(true, rel=0.03)
