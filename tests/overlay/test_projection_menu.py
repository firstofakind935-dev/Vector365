import pytest

from tests.overlay.test_model import session, state, tag, world  # noqa: F401 (fixture)
from vector365.overlay.menu import build_menu, handoff_prompt
from vector365.overlay.projection import Projection
from vector365.shared.grid import Similarity

# --- projection --------------------------------------------------------------------


def test_capture_and_logical_agree_with_dpi_scaling():
    # map area at logical (100, 50); 1.5x display scaling; capture pixel -> grid is 0.02 nm/px
    proj = Projection(Similarity(0.02, 0, 10.0, 20.0), (100, 50, 400, 300), dpr=1.5)
    # logical (100, 50) is capture pixel (0, 0)
    assert proj.to_grid((100, 50)) == pytest.approx((10.0, 20.0))
    # logical (200, 50) is capture pixel (150, 0)
    assert proj.to_grid((200, 50)) == pytest.approx((13.0, 20.0))
    assert proj.to_screen((13.0, 20.0)) == pytest.approx((200, 50))
    assert proj.capture_to_screen((150, 0)) == pytest.approx((200, 50))
    assert proj.nm_per_px == pytest.approx(0.03)


def test_centred_puts_point_in_middle_with_span():
    proj = Projection.centred((0, 0, 800, 600), 1.25, (20.0, 21.0), span_nm=16.0)
    assert proj.to_grid((400, 300)) == pytest.approx((20.0, 21.0))
    assert proj.to_grid((800, 300))[0] - proj.to_grid((0, 300))[0] == pytest.approx(16.0)


def test_pan_moves_outline_with_the_mouse():
    proj = Projection.centred((0, 0, 800, 600), 1.0, (20.0, 21.0), 16.0)
    g = proj.to_grid((300, 200))
    moved = proj.panned(25, -10)
    assert moved.to_screen(g) == pytest.approx((325, 190))


def test_zoom_keeps_point_under_cursor():
    proj = Projection.centred((0, 0, 800, 600), 1.0, (20.0, 21.0), 16.0)
    g = proj.to_grid((500, 100))
    z = proj.zoomed(1.5, (500, 100))
    assert z.to_grid((500, 100)) == pytest.approx(g)
    assert z.nm_per_px == pytest.approx(proj.nm_per_px / 1.5)


def test_contains():
    proj = Projection(Similarity.identity(), (100, 100, 50, 50))
    assert proj.contains((120, 120)) and not proj.contains((10, 120))


# --- right-click menu --------------------------------------------------------------

def actions(items):
    return [i.action or i.label for i in items]


def test_untagged_blip_offers_tagging_to_staff_only(world):
    assert actions(build_menu(state(world), None, "b1")) == ["tag.create"]
    assert build_menu(state(world, "ME_OBS", role="observer"), None, "b1") == []


def test_unassumed_tag(world):
    s = state(world, tags=[tag("t1", "DAL68")])
    assert actions(build_menu(s, s.tag_view("t1"), "b1")) == ["plan", "assume", "vector", "wallop"]


def test_my_tag_has_handoff_list(world):
    s = state(world, sessions=[session("IRFD_APP", "120.400")], tags=[tag("t1", "DAL68", owner="IRFD_TWR")])
    items = build_menu(s, s.tag_view("t1"), "b1", suggested="IRFD_APP")
    assert actions(items) == ["plan", "Handoff →", "release", "vector", "wallop", "tag.edit", "tag.remove"]
    handoff = items[1].children
    assert [(c.arg, c.default) for c in handoff] == [("IRFD_APP", True), ("UNICOM", False)]


def test_someone_elses_tag(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == ["plan", "wallop"]


def test_offered_to_me_and_uncertain(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_APP", offer_to="IRFD_TWR")])
    items = build_menu(s, s.tag_view("t1"), "b4", uncertain=True)
    assert actions(items) == ["plan", "confirm", "accept", "refuse", "wallop"]
    assert items[1].arg == "b4"


def test_observer_sees_only_flight_plan(world):
    s = state(world, "ME_OBS", role="observer", tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == ["plan"]


def test_handoff_prompt_suggests_neighbour_or_unicom(world):
    s = state(world, "IRFD_CTR", sessions=[session("ISAU_CTR", "125.000")],
              tags=[tag("t1", "DAL68", owner="IRFD_CTR")])
    items = handoff_prompt(s, s.tag_view("t1"), "ISAU")
    assert items[0].default and items[0].arg == "ISAU_CTR" and "125.000" in items[0].label
    assert "UNICOM" in [i.arg for i in items]
    items = handoff_prompt(s, s.tag_view("t1"), "ILAR")
    assert items[0].arg == "UNICOM" and "122.800" in items[0].label


# --- line-up by clicking airports -------------------------------------------------

def test_two_airports_fix_scale_and_position():
    guess = Projection.centred((100, 50, 800, 600), 1.25, (0.0, 0.0), 50.0)
    # true view: 0.04 nm per logical px; airport A (20, 21) at (300, 200), B (27, 8) at (475, -125)
    pairs = [((300, 200), (20.0, 21.0)), ((475, -125), (27.0, 8.0))]
    fit = Projection.fit((100, 50, 800, 600), 1.25, pairs, guess)
    assert fit.to_grid((300, 200)) == pytest.approx((20.0, 21.0))
    assert fit.to_grid((475, -125)) == pytest.approx((27.0, 8.0))
    assert fit.nm_per_px == pytest.approx(0.04)
    assert fit.capture_to_grid.b == 0   # never rotated


def test_more_airports_average_out_click_error():
    true = Similarity(0.04, 0, 8.0, 13.0)
    airports = [(20.0, 21.0), (27.0, 8.0), (14.0, 25.0), (30.0, 18.0)]
    errors = [(2, -1), (-1, 2), (1, 1), (-2, -2)]
    pairs = [((p[0] + e[0], p[1] + e[1]), g) for g, e in zip(airports, errors)
             for p in [true.inverse().apply(g)]]
    fit = Projection.fit((0, 0, 800, 600), 1.0, pairs, Projection.centred((0, 0, 800, 600), 1.0, (0, 0), 50))
    for g in airports:
        # each click is up to ~2 px (0.09 nm) off; the fit is no worse than one click
        assert fit.to_grid(true.inverse().apply(g)) == pytest.approx(g, abs=0.08)


def test_one_airport_keeps_scale_and_moves_outline():
    guess = Projection.centred((0, 0, 800, 600), 1.0, (0.0, 0.0), 16.0)
    fit = Projection.fit((0, 0, 800, 600), 1.0, [((250, 320), (20.0, 21.0))], guess)
    assert fit.to_grid((250, 320)) == pytest.approx((20.0, 21.0))
    assert fit.nm_per_px == pytest.approx(guess.nm_per_px)


def test_bad_clicks_keep_the_guess():
    guess = Projection.centred((0, 0, 800, 600), 1.0, (0.0, 0.0), 16.0)
    same_spot = [((100, 100), (20.0, 21.0)), ((100, 100), (27.0, 8.0))]
    assert Projection.fit((0, 0, 800, 600), 1.0, same_spot, guess) is guess
