import pytest

from vector365.overlay.mousewatch import MouseWatch

AREA = (100, 100, 400, 300)   # physical px


def test_drag_that_starts_on_the_map_pans():
    m = MouseWatch()
    assert m.poll(AREA, (200, 200), True, [], 1.25) == (None, 0)   # press
    motion, ticks = m.poll(AREA, (230, 190), True, [], 1.25)
    assert ticks == 0 and motion.apply((0.0, 0.0)) == pytest.approx((30.0, -10.0))


def test_drag_from_outside_the_map_is_ignored():
    m = MouseWatch()
    m.poll(AREA, (50, 50), True, [], 1.25)
    assert m.poll(AREA, (200, 200), True, [], 1.25) == (None, 0)


def test_wheel_zooms_about_the_cursor_in_capture_px():
    m = MouseWatch()
    motion, ticks = m.poll(AREA, (300, 250), False, [(300, 250, 1)], 1.25)
    assert ticks == 1
    assert motion.apply((200.0, 150.0)) == pytest.approx((200.0, 150.0))   # cursor point stays
    assert motion.scale == pytest.approx(1.25)


def test_wheel_outside_the_map_is_ignored():
    m = MouseWatch()
    assert m.poll(AREA, (0, 0), False, [(0, 0, 1)], 1.25) == (None, 0)
