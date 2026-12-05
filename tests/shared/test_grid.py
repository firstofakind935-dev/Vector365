import math

import pytest

from vector365.shared.grid import Similarity, world_map_px_to_grid


def close(p, q, tol=1e-9):
    return math.isclose(p[0], q[0], abs_tol=tol) and math.isclose(p[1], q[1], abs_tol=tol)


def test_identity_leaves_points_alone():
    assert close(Similarity.identity().apply((3.0, -2.0)), (3.0, -2.0))


def test_from_matrix_matches_game_frame_layout():
    # [[a, -b, tx], [b, a, ty]]
    s = Similarity.from_matrix([[2.0, -0.0, 10.0], [0.0, 2.0, 20.0]])
    assert close(s.apply((1.0, 1.0)), (12.0, 22.0))


def test_from_point_pairs_recovers_scale_and_translation():
    s = Similarity.from_point_pairs((0, 0), (10, 10), (10, 0), (30, 10))
    assert math.isclose(s.scale, 2.0)
    assert close(s.apply((5, 5)), (20, 20))


def test_from_point_pairs_rejects_identical_sources():
    with pytest.raises(ValueError):
        Similarity.from_point_pairs((1, 1), (0, 0), (1, 1), (5, 5))


def test_inverse_round_trips():
    s = Similarity(0.5, 0.2, 3.0, -4.0)
    p = (7.0, 9.0)
    assert close(s.inverse().apply(s.apply(p)), p)


def test_then_composes_in_order():
    scale2 = Similarity(2.0, 0.0, 0.0, 0.0)
    shift = Similarity(1.0, 0.0, 5.0, 0.0)
    assert close(scale2.then(shift).apply((1.0, 0.0)), (7.0, 0.0))
    assert close(shift.then(scale2).apply((1.0, 0.0)), (12.0, 0.0))


def test_world_map_px_to_grid_uses_24_px_per_nm():
    assert close(world_map_px_to_grid((48.0, 24.0)), (2.0, 1.0))
