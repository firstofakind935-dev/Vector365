import pytest

from vector365.overlay.vectoring import HEADING_LINE_NM, bearing, heading_end, heading_line_px, snap_heading


@pytest.mark.parametrize("deg, want", [(0, 360), (2.4, 360), (2.6, 5), (93, 95), (357.4, 355),
                                       (357.6, 360), (180, 180), (271.2, 270)])
def test_snap_to_five_degrees_north_is_360(deg, want):
    assert snap_heading(deg) == want


def test_bearing_grid_north_is_up():
    assert bearing((10, 10), (10, 5)) == pytest.approx(0)      # y grows south
    assert bearing((10, 10), (15, 10)) == pytest.approx(90)
    assert bearing((10, 10), (10, 15)) == pytest.approx(180)
    assert bearing((10, 10), (5, 10)) == pytest.approx(270)


def test_heading_end_points_along_heading_on_screen():
    assert heading_end(100, 100, 360, 50) == pytest.approx((100, 50))
    assert heading_end(100, 100, 90, 50) == pytest.approx((150, 100))
    assert heading_end(100, 100, 225, 50) == pytest.approx((100 - 35.355, 100 + 35.355), abs=1e-3)


def test_heading_line_is_a_fixed_distance_on_the_map_whatever_the_zoom():
    assert HEADING_LINE_NM == pytest.approx(0.95)
    assert heading_line_px(0.02) == pytest.approx(47.5)     # zoomed in: longer on screen
    assert heading_line_px(0.04) == pytest.approx(23.75)    # zoomed out: shorter
