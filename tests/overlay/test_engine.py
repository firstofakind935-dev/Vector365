import numpy as np
import pytest

from tests.overlay.conftest import paint_plane
from vector365.overlay.vision.engine import MAX_UNREADABLE, VisionEngine
from vector365.overlay.vision.view import ViewModel
from vector365.overlay.vision.viewtrack import FrameDelta
from vector365.shared.grid import Similarity

NM_PER_PX = 0.05


def delta(scale=1.0, dx=0.0, dy=0.0, ok=True, c=(100.0, 100.0)):
    return FrameDelta(scale, dx, dy, c[0], c[1], confidence=0.9 if ok else 0.0, ok=ok)


# --- view model ---------------------------------------------------------------

def test_unlocked_view_is_not_active():
    view = ViewModel()
    assert not view.active
    view.apply(delta(dx=5))
    assert view.screen_to_grid is None


def test_pan_keeps_map_points_fixed():
    view = ViewModel()
    view.lock(Similarity(NM_PER_PX, 0, 10.0, 20.0))
    before = view.to_grid((50, 60))
    view.apply(delta(dx=12, dy=-4))          # content moved right 12, up 4
    assert view.to_grid((62, 56)) == pytest.approx(before)
    assert view.to_screen(before) == pytest.approx((62, 56))


def test_zoom_keeps_map_points_fixed():
    view = ViewModel()
    view.lock(Similarity(NM_PER_PX, 0, 10.0, 20.0))
    before = view.to_grid((150, 100))
    view.apply(delta(scale=2.0))             # zoom x2 about (100, 100): (150,100) -> (200,100)
    assert view.to_grid((200, 100)) == pytest.approx(before)
    assert view.screen_to_grid.scale == pytest.approx(NM_PER_PX / 2)


def test_bad_delta_loses_alignment_and_recentre_restores():
    view = ViewModel()
    ref = Similarity(NM_PER_PX, 0, 10.0, 20.0)
    view.lock(ref)
    view.apply(delta(dx=30))
    view.apply(delta(ok=False))
    assert view.lost and not view.active
    view.apply(delta(dx=5))                  # ignored while lost
    view.recentre()
    assert view.active and view.screen_to_grid == ref


# --- engine (real screenshot + painted aircraft) ------------------------------

SIZE = 400


def frame(minimap, cam_x, cam_y, planes):
    img = minimap.copy()
    for x, y in planes:
        paint_plane(img, x, y)
    return img[cam_y:cam_y + SIZE, cam_x:cam_x + SIZE].copy()


def locked_engine(cam_x, cam_y):
    view = ViewModel()
    # capture pixel p shows image pixel p + cam; say grid = image pixel * NM_PER_PX
    view.lock(Similarity(NM_PER_PX, 0, cam_x * NM_PER_PX, cam_y * NM_PER_PX))
    return VisionEngine(view)


def test_engine_reports_aircraft_in_grid_through_a_pan(minimap):
    engine = locked_engine(300, 250)
    r1 = engine.process(frame(minimap, 300, 250, [(420, 380), (560, 470)]))
    assert not r1.lost
    got = sorted((round(x / NM_PER_PX), round(y / NM_PER_PX)) for _, x, y in r1.sightings)
    assert got == [(420, 380), (560, 470)]

    # camera pans 20 px right / 10 px down; first aircraft moves 3 px east on the map
    r2 = engine.process(frame(minimap, 320, 260, [(423, 380), (560, 470)]))
    got2 = {sid: (x / NM_PER_PX, y / NM_PER_PX) for sid, x, y in r2.sightings}
    ids1 = {sid for sid, _, _ in r1.sightings}
    assert set(got2) == ids1  # same local ids kept through the pan
    assert sorted(got2.values()) == [pytest.approx((423, 380), abs=1.0), pytest.approx((560, 470), abs=1.0)]


def test_engine_lost_on_garbage_frame_sends_nothing(minimap):
    engine = locked_engine(300, 250)
    engine.process(frame(minimap, 300, 250, [(420, 380)]))
    noise = np.random.default_rng(3).integers(0, 255, (SIZE, SIZE, 3), dtype=np.uint8)
    r = engine.process(noise)
    assert not r.lost and r.sightings == []      # one bad frame: retry, send nothing
    for _ in range(MAX_UNREADABLE):
        r = engine.process(noise)
    assert r.lost and r.sightings == []


def test_engine_recovers_after_a_few_unreadable_frames(minimap):
    """A blurry frame mid-zoom: keep the last readable frame and pick up again from it."""
    engine = locked_engine(300, 250)
    engine.process(frame(minimap, 300, 250, [(420, 380)]))
    noise = np.random.default_rng(3).integers(0, 255, (SIZE, SIZE, 3), dtype=np.uint8)
    for _ in range(3):
        engine.process(noise)
    r = engine.process(frame(minimap, 320, 260, [(420, 380)]))   # panned meanwhile
    assert not r.lost
    assert [(round(x / NM_PER_PX), round(y / NM_PER_PX)) for _, x, y in r.sightings] == [(420, 380)]


def test_recentre_resumes_from_reference(minimap):
    engine = locked_engine(300, 250)
    engine.process(frame(minimap, 300, 250, []))
    for _ in range(MAX_UNREADABLE + 1):
        engine.process(np.random.default_rng(3).integers(0, 255, (SIZE, SIZE, 3), dtype=np.uint8))
    assert engine.view.lost
    engine.recentre()
    r = engine.process(frame(minimap, 300, 250, [(420, 380)]))  # user put the map back on the saved view
    assert not r.lost
    assert [(round(x / NM_PER_PX), round(y / NM_PER_PX)) for _, x, y in r.sightings] == [(420, 380)]


def test_apply_motion_moves_view_and_clears_lost():
    v = ViewModel()
    v.lock(Similarity(0.5, 0.0, 0.0, 0.0))
    v.lost = True
    v.apply_motion(Similarity(1.0, 0.0, 10.0, 0.0))   # map content moved 10 px right
    assert v.to_grid((10.0, 0.0)) == pytest.approx((0.0, 0.0))
    assert not v.lost


def test_recentre_on_keeps_zoom_and_moves_centre():
    v = ViewModel()
    v.lock(Similarity(0.5, 0.0, 100.0, 100.0))
    v.recentre_on((7.0, 8.0), (200.0, 150.0))
    assert v.screen_to_grid.scale == pytest.approx(0.5)
    assert v.to_grid((200.0, 150.0)) == pytest.approx((7.0, 8.0))


def test_wheel_learner_uses_median_of_single_ticks():
    from vector365.overlay.vision.engine import WheelLearner
    w = WheelLearner()
    for s in (1.2, 1.25, 1.3):
        w.add(s, 1)
    w.add(1 / 1.25, -1)
    w.add(1.9, 2)          # two ticks: ignored
    assert w.factor == pytest.approx(1.25)


def test_wheel_learner_ignores_silly_values():
    from vector365.overlay.vision.engine import WheelLearner
    w = WheelLearner()
    for _ in range(5):
        w.add(1.01, 1)
    assert w.factor is None


def test_engine_uses_mouse_motion_only_for_unreadable_frames():
    v = ViewModel()
    v.lock(Similarity(1.0, 0.0, 0.0, 0.0))
    e = VisionEngine(v)
    bad = FrameDelta(1.0, 0.0, 0.0, 0.0, 0.0, 0.0, False)
    e.add_mouse(Similarity(1.0, 0.0, 5.0, 0.0), 0)
    e._apply_delta(bad)
    assert not v.lost
    assert v.to_grid((5.0, 0.0)) == pytest.approx((0.0, 0.0))
    good = FrameDelta(1.0, 3.0, 0.0, 0.0, 0.0, 1.0, True)
    e.add_mouse(Similarity(1.0, 0.0, 99.0, 0.0), 0)   # ignored: the image measured it
    e._apply_delta(good)
    assert v.to_grid((8.0, 0.0)) == pytest.approx((0.0, 0.0))
