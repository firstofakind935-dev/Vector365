import pytest

from vector365.shared.stations import Coverage
from vector365.shared.world import World


@pytest.fixture(scope="module")
def world():
    return World.load()


def test_all_nine_firs_loaded(world):
    assert set(world.airspace.firs) == {"IRFD", "ISKP", "ISAU", "ILAR", "IGRV", "ITKO", "IPPH", "IZOL", "IBTH"}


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
