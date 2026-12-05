import pytest

from vector365.shared.airspace import Airspace

# Three FIRs in a row: A | B | C, each 10x10 nm. C is separated from B by a 5 nm gap.
SECTORS = {
    "firs": [
        {"id": "A", "points": [[0, 0], [10, 0], [10, 10], [0, 10]]},
        {"id": "B", "points": [[10, 0], [20, 0], [20, 10], [10, 10]]},
        {"id": "C", "points": [[25, 0], [35, 0], [35, 10], [25, 10]]},
    ],
    "tmas": [{"id": "A", "points": [[2, 2], [8, 2], [8, 8], [2, 8]]}],
    "alternate_firs": [],
}


@pytest.fixture
def airspace():
    return Airspace.from_json(SECTORS)


def test_fir_at(airspace):
    assert airspace.fir_at(5, 5) == "A"
    assert airspace.fir_at(15, 5) == "B"
    assert airspace.fir_at(22, 5) is None


def test_fir_at_prefers_smallest_when_overlapping():
    data = {"firs": [
        {"id": "BIG", "points": [[0, 0], [100, 0], [100, 100], [0, 100]]},
        {"id": "SMALL", "points": [[10, 10], [20, 10], [20, 20], [10, 20]]},
    ], "tmas": [], "alternate_firs": []}
    assert Airspace.from_json(data).fir_at(15, 15) == "SMALL"


def test_neighbours_share_an_edge(airspace):
    assert airspace.neighbours("A") == frozenset({"B"})
    assert airspace.neighbours("B") == frozenset({"A"})
    assert airspace.neighbours("C") == frozenset()


def test_distance_to_boundary(airspace):
    assert airspace.distance_to_boundary("A", 5, 5) == pytest.approx(5.0)
    assert airspace.distance_to_boundary("A", 9, 5) == pytest.approx(1.0)


def test_project_path_extends_last_leg():
    assert Airspace.project_path([(0, 0), (1, 0)], 3.0) == pytest.approx((4.0, 0.0))


def test_project_path_needs_movement():
    assert Airspace.project_path([(1, 1), (1, 1)], 3.0) is None
    assert Airspace.project_path([(1, 1)], 3.0) is None


def test_fir_ahead(airspace):
    assert airspace.fir_ahead("A", [(8, 5), (9, 5)], 2.0) == "B"
    assert airspace.fir_ahead("A", [(5, 5), (6, 5)], 2.0) is None   # still inside A
    assert airspace.fir_ahead("B", [(18, 5), (19, 5)], 2.0) == "UNICOM"  # into the gap


def test_tma_polygons_loaded(airspace):
    assert set(airspace.tmas) == {"A"}
