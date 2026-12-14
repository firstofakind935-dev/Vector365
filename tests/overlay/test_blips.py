import numpy as np
import pytest

from tests.overlay.conftest import paint_plane
from vector365.overlay.vision.blips import BlipConfig, detect_blips


def test_real_screenshot_without_other_aircraft_has_no_blips(minimap):
    # Brownish terrain, the green own-aircraft icon and white runway lines must not count.
    assert detect_blips(minimap) == []


def test_finds_painted_aircraft_with_centres(minimap):
    img = minimap.copy()
    for x, y in [(100, 100), (600, 300), (870, 640)]:   # water, land, near the coast
        paint_plane(img, x, y)
    blips = detect_blips(img)
    assert [(round(b.x), round(b.y)) for b in blips] == [(100, 100), (600, 300), (870, 640)]
    assert all(b.area == 45 for b in blips)  # plus shape: 27 + 27 - 9 overlap


def test_ignores_specks_and_huge_red_areas(minimap):
    img = minimap.copy()
    img[50, 50] = (225, 45, 45)                     # single noisy pixel
    img[700:760, 700:760] = (225, 45, 45)           # big red block (not an aircraft)
    paint_plane(img, 300, 900)
    assert [(round(b.x), round(b.y)) for b in detect_blips(img)] == [(300, 900)]


def test_dark_red_is_not_an_aircraft(minimap):
    img = minimap.copy()
    paint_plane(img, 200, 200, color=(120, 40, 40))  # too dark
    assert detect_blips(img) == []


def test_thresholds_are_configurable(minimap):
    img = minimap.copy()
    paint_plane(img, 200, 200, color=(120, 40, 40))
    assert len(detect_blips(img, BlipConfig(min_red=100, min_dominance=60, min_peak_dominance=60))) == 1


def test_touching_aircraft_form_one_bigger_blip(minimap):
    img = minimap.copy()
    paint_plane(img, 400, 400, size=6)   # 13 px: closer to the real 22-30 px icons, whose
    paint_plane(img, 404, 400, size=6)   # wings keep two touching planes from looking solid
    blips = detect_blips(img)
    assert len(blips) == 1
    assert blips[0].area > 69
    assert blips[0].x == pytest.approx(402, abs=0.6)


REAL_PLANES = [(285, 32), (581, 271), (675, 314), (603, 346), (658, 351), (617, 403)]
REAL_PLAYERS = [(709, 231), (653, 298), (610, 460)]   # small solid red triangles (on foot)


def _real_map():
    from pathlib import Path

    import numpy as np
    from PIL import Image

    img = Image.open(Path(__file__).parents[1] / "fixtures" / "map_real_aircraft.png").convert("RGB")
    return np.ascontiguousarray(np.asarray(img))


def test_real_map_finds_every_plane_and_ignores_players_and_cars():
    # Real ATC24 capture after the map update: red plane icons are aircraft; players on
    # foot are small solid red triangles; parked red cars (~170,84,72) are dull.
    found = [(round(b.x), round(b.y)) for b in detect_blips(_real_map())]
    assert len(found) == len(REAL_PLANES), found
    for x, y in REAL_PLANES:
        assert any(abs(fx - x) <= 3 and abs(fy - y) <= 3 for fx, fy in found), (x, y, found)


def test_solid_red_triangle_is_a_player_not_an_aircraft(minimap):
    img = minimap.copy()
    for row in range(12):                       # filled triangle, 12 px tall
        img[300 + row, 300:300 + row + 1] = (225, 30, 20)
    paint_plane(img, 600, 300)
    assert [(round(b.x), round(b.y)) for b in detect_blips(img)] == [(600, 300)]


def _heli():
    from pathlib import Path
    from PIL import Image
    return np.array(Image.open(Path(__file__).parent.parent / "fixtures" / "helicopter.png").convert("RGB"))


def test_helicopter_is_an_aircraft():
    (blip,) = detect_blips(_heli())
    assert (blip.x, blip.y) == pytest.approx((30.5, 30), abs=1.5)


def test_helicopter_with_blades_apart_from_the_body_is_still_one_aircraft():
    img = _heli()
    yy, xx = np.mgrid[:img.shape[0], :img.shape[1]]
    r = np.hypot(xx - 30, yy - 30)
    img[(r >= 3) & (r < 4.5)] = (90, 90, 90)          # a 1-2 px gap all round the body
    (blip,) = detect_blips(img)
    assert (blip.x, blip.y) == pytest.approx((30.5, 30), abs=2.5)
