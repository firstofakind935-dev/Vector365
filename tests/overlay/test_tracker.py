import math
from vector365.overlay.vision.blips import Blip
from vector365.overlay.vision.tracker import LocalTracker
from vector365.shared.grid import Similarity

STILL = Similarity.identity()


def b(x, y, area=45):
    return Blip(float(x), float(y), area)


def positions(tracks):
    return {t.id: (round(t.x), round(t.y)) for t in tracks}


def test_new_blips_get_stable_ids():
    tr = LocalTracker()
    first = tr.update([b(10, 10), b(100, 100)], STILL)
    ids = {t.id for t in first}
    second = tr.update([b(12, 11), b(103, 99)], STILL)
    assert {t.id for t in second} == ids
    assert sorted(positions(second).values()) == [(12, 11), (103, 99)]


def test_map_pan_is_applied_before_matching():
    tr = LocalTracker(max_jump_px=10)
    (t,) = tr.update([b(100, 100)], STILL)
    # the map was dragged 50 px right; the aircraft itself barely moved on the map
    (t2,) = tr.update([b(151, 100)], Similarity(1, 0, 50, 0))
    assert t2.id == t.id


def test_missing_blip_kept_for_a_few_frames_then_dropped():
    tr = LocalTracker(max_missed=2)
    (t,) = tr.update([b(10, 10)], STILL)
    assert [x.id for x in tr.update([], STILL)] == [t.id]      # missed 1
    assert [x.id for x in tr.update([], STILL)] == [t.id]      # missed 2
    assert tr.update([], STILL) == []                         # gone
    assert tr.update([b(10, 10)], STILL)[0].id != t.id        # comes back as a new track


def test_visible_tracks_exclude_missed_ones():
    tr = LocalTracker()
    tr.update([b(10, 10), b(200, 200)], STILL)
    tr.update([b(10, 10)], STILL)
    assert len(tr.visible()) == 1


def test_merge_then_split_marks_both_uncertain():
    tr = LocalTracker(max_jump_px=20)
    a, c = tr.update([b(100, 100), b(120, 100)], STILL)
    merged = tr.update([b(110, 100, area=80)], STILL)
    assert {t.id for t in merged} == {a.id, c.id}
    assert all(t.merged for t in merged)
    assert positions(merged)[a.id] == positions(merged)[c.id] == (110, 100)
    split = tr.update([b(98, 100), b(122, 100)], STILL)
    assert {t.id for t in split} == {a.id, c.id}
    assert all(t.uncertain and not t.merged for t in split)


def test_confirm_clears_uncertain():
    tr = LocalTracker(max_jump_px=20)
    a, c = tr.update([b(100, 100), b(120, 100)], STILL)
    tr.update([b(110, 100, area=80)], STILL)
    tr.update([b(98, 100), b(122, 100)], STILL)
    tr.confirm(a.id)
    assert not tr.get(a.id).uncertain and tr.get(c.id).uncertain


def test_far_jump_is_a_new_track():
    tr = LocalTracker(max_jump_px=20)
    (t,) = tr.update([b(10, 10)], STILL)
    tracks = tr.update([b(300, 300)], STILL)
    assert t.id not in {x.id for x in tr.visible()}
    assert len(tracks) == 2  # old one coasting (missed), new one visible


def _fly(tr, frames, start_a, start_c, va, vc, merge_within=4.0):
    """Two aircraft flying straight; within `merge_within` px they show as one blob."""
    ax, ay = start_a
    cx, cy = start_c
    out = None
    for _ in range(frames):
        ax, ay, cx, cy = ax + va[0], ay + va[1], cx + vc[0], cy + vc[1]
        if math.dist((ax, ay), (cx, cy)) < merge_within:
            out = tr.update([b((ax + cx) / 2, (ay + cy) / 2, area=80)], STILL)
        else:
            out = tr.update([b(ax, ay), b(cx, cy)], STILL)
    return out, (ax, ay), (cx, cy)


def test_crossing_aircraft_keep_their_own_tag():
    """Head-on, passing through each other: each track stays with the aircraft going its way."""
    tr = LocalTracker()
    a, c = tr.update([b(100, 100), b(140, 100)], STILL)
    tracks, pa, pc = _fly(tr, 40, (100, 100), (140, 100), (1.0, 0.0), (-1.0, 0.0))
    by_id = {t.id: (t.x, t.y) for t in tracks}
    assert math.dist(by_id[a.id], pa) < 2 and math.dist(by_id[c.id], pc) < 2
    assert not tr.get(a.id).uncertain and not tr.get(c.id).uncertain


def test_crossing_at_an_angle_keeps_tags():
    tr = LocalTracker()
    a, c = tr.update([b(100, 100), b(100, 140)], STILL)
    tracks, pa, pc = _fly(tr, 40, (100, 100), (100, 140), (0.8, 0.8), (0.8, -0.8))
    by_id = {t.id: (t.x, t.y) for t in tracks}
    assert math.dist(by_id[a.id], pa) < 2 and math.dist(by_id[c.id], pc) < 2


def test_velocity_survives_a_map_zoom():
    tr = LocalTracker()
    (t,) = tr.update([b(100, 100)], STILL)
    for i in range(1, 30):
        tr.update([b(100 + i, 100)], STILL)
    zoom = Similarity(2.0, 0.0, -100.0, -100.0)         # map zoomed 2x about (100, 100)
    (t2,) = tr.update([b(2 * 130 - 100 + 2, 100)], zoom)
    assert t2.id == t.id and tr.get(t.id).vx > 1.5       # on-screen speed doubled
