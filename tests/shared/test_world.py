import pytest

from vector365.shared.stations import Coverage, Pos
from vector365.shared.world import World


@pytest.fixture(scope="module")
def world():
    return World.load()


def test_nine_firs_make_eight_sectors_with_iskp_inside_ibth(world):
    assert set(world.airspace.firs) == {"IRFD", "ISAU", "ILAR", "IGRV", "ITKO", "IPPH", "IZOL", "IBTH"}


def test_iskp_and_ibth_share_one_controller(world):
    skp = world.airports["ISKP"]
    assert world.airport_fir["ISKP"] == "IBTH"
    assert world.airspace.fir_at(skp.x, skp.y) == "IBTH"
    assert world.airspace.firs["IBTH"].geom_type == "Polygon"
    assert "IZOL" in world.airspace.neighbours("IBTH")          # ISKP's old neighbour, now IBTH's
    assert "ISKP" not in world.airspace.neighbours("IBTH")
    # crossing the old ISKP/IBTH border is not a handoff
    assert world.airspace.fir_ahead("IBTH", [(26.0, 16.0), (26.0, 18.5)], 1.0) is None
    # the old border is still drawn, faintly
    (border,) = world.airspace.inner_borders
    assert border[0] == pytest.approx((24.62, 18.03), abs=0.02) and border[-1] == pytest.approx((28.5, 16.71), abs=0.02)
    # one controller: IBTH_CTR covers ISKP too, and ISKP_CTR would sit in the same slot
    c = Coverage(world.airport_fir, world.fir_neighbours, ["IBTH_CTR"])
    assert c.covering("ISKP", Pos.TWR) == "IBTH_CTR"
    assert c.top_station("IBTH") == "IBTH_CTR"
    c = Coverage(world.airport_fir, world.fir_neighbours, ["ISKP_CTR"])
    assert c.covering("IBTH", Pos.APP) == "ISKP_CTR"


def test_main_airports_sit_in_their_own_fir(world):
    for icao in ("IRFD", "ITKO", "IPPH", "IZOL", "ILAR", "IBTH", "ISAU", "IGRV"):
        assert world.airport_fir[icao] == icao, icao


def test_satellite_airport_in_parent_fir(world):
    assert world.airport_fir["IMLR"] == "IRFD"


def test_ibth_borders_irfd_and_ipph(world):
    assert {"IRFD", "IPPH"} <= world.airspace.neighbours("IBTH")


def test_frequencies(world):
    assert world.frequency("IRFD_APP") == "120.400"
    assert world.frequency("IRFD_CTR") == "124.850"
    assert world.frequency("NOPE_TWR") is None
    assert world.unicom_frequency == "122.800"


def test_game_frame_transform_is_a_small_scale(world):
    assert world.grid_from_game.scale == pytest.approx(0.0306756, rel=1e-4)


def test_coverage_builds_from_world(world):
    c = Coverage(world.airport_fir, world.fir_neighbours, ["IBTH_CTR", "IRFD_CTR"])
    assert "IRFD_CTR" in [e.label for e in c.relevant("IBTH_CTR")]


def test_navaids_load_waypoints_and_vors_in_grid_nm():
    from vector365.shared.world import World
    w = World.load()
    by_id = {n.ident: n for n in w.navaids}
    assert sum(n.kind == "vor" for n in w.navaids) == 33
    assert sum(n.kind == "waypoint" for n in w.navaids) == 163
    # the RFD VOR sits at Greater Rockford, EXMOR on mainland Rockford's south-west lobe
    rfd, irfd = by_id["RFD"], w.airports["IRFD"]
    assert rfd.kind == "vor" and abs(rfd.x - irfd.x) < 0.5 and abs(rfd.y - irfd.y) < 0.5
    assert w.airport_fir.get("IRFD") == w.airspace.fir_at(by_id["EXMOR"].x, by_id["EXMOR"].y)


def test_apron_stations_from_the_frequency_sheet(world):
    assert world.frequency("ISAU_APRON") == "130.885"
    assert world.frequency("USS_APRON") == "127.750"
    assert world.frequency("HMS_APRON") == "120.750"


def test_connect_box_offers_apron_only_where_there_is_one(world):
    from vector365.overlay.ui.panels import station_options
    opts = station_options(world)
    assert "ISAU_APRON" in opts and "ISAU_GND" in opts
    assert "IRFD_APRON" not in opts


def test_lukla_has_only_a_tower(world):
    from vector365.overlay.ui.panels import station_options
    from vector365.shared.roles import Role
    from vector365.shared.stations import validate_connect
    opts = station_options(world)
    assert "ILKL_TWR" in opts and "ILKL_GND" not in opts and "ILKL_DEL" not in opts
    known = set(world.airports)
    for cs in ("ILKL_GND", "ILKL_DEL"):
        assert validate_connect(Role.CONTROLLER, cs, known, set(), world.unavailable_stations) == "no_such_station"
    assert validate_connect(Role.CONTROLLER, "ILKL_TWR", known, set(), world.unavailable_stations) is None


def test_every_tower_only_airport_hides_ground_and_delivery(world):
    from vector365.overlay.ui.panels import station_options
    opts = set(station_options(world))
    for icao in ("IBAR", "IBLT", "IBTH", "IDCS", "IGAR", "IHEN", "IIAB", "IJAF", "ILKL", "IPAP", "ISCM", "ISKP"):
        assert f"{icao}_TWR" in opts and f"{icao}_GND" not in opts and f"{icao}_DEL" not in opts, icao
    assert {"IRFD_GND", "IRFD_DEL", "ILAR_GND", "ILAR_DEL", "ISAU_GND"} <= opts   # these have ground


def test_obscure_airfields_without_stations_are_gone(world):
    assert not {"OWO", "SHV", "TVO"} & set(world.airports)
    assert "ITRN" in world.airports                     # Training Centre stays
    staffed = {cs.rpartition("_")[0] for cs in world.frequencies}
    assert set(world.airports) - staffed == {"ITRN"}
