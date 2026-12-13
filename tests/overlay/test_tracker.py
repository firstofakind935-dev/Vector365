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
