from vector365.shared.matching import MATCH_RADIUS_NM, match_sightings


def test_nearest_within_radius():
    tags = {"t1": (0.0, 0.0), "t2": (10.0, 0.0)}
    sightings = [("a", 0.5, 0.0), ("b", 9.0, 0.0), ("c", 50.0, 50.0)]
    assert match_sightings(tags, sightings) == {"a": "t1", "b": "t2"}


def test_each_tag_and_sighting_used_once_closest_pair_wins():
    tags = {"t1": (0.0, 0.0)}
    sightings = [("far", 1.0, 0.0), ("near", 0.2, 0.0)]
    assert match_sightings(tags, sightings) == {"near": "t1"}


def test_two_tags_two_close_sightings_assigned_globally_closest_first():
    tags = {"t1": (0.0, 0.0), "t2": (1.0, 0.0)}
    sightings = [("a", 0.9, 0.0), ("b", 0.1, 0.0)]
    assert match_sightings(tags, sightings) == {"b": "t1", "a": "t2"}


def test_radius_boundary():
    assert match_sightings({"t": (0, 0)}, [("s", MATCH_RADIUS_NM, 0)]) == {"s": "t"}
    assert match_sightings({"t": (0, 0)}, [("s", MATCH_RADIUS_NM + 0.01, 0)]) == {}


def test_kept_match_wins_over_a_closer_tag():
    """Two aircraft crossing: by distance they'd swap tags; the overlay's own track ids win."""
    tags = {"t1": (0.0, 0.0), "t2": (0.6, 0.0)}
    sightings = [("a", 0.5, 0.0), ("b", 0.1, 0.0)]       # a is now nearer t2, b nearer t1
    assert match_sightings(tags, sightings) == {"a": "t2", "b": "t1"}
    assert match_sightings(tags, sightings, keep={"a": "t1", "b": "t2"}) == {"a": "t1", "b": "t2"}


def test_kept_match_still_needs_to_be_in_range():
    tags = {"t1": (0.0, 0.0)}
    assert match_sightings(tags, [("a", MATCH_RADIUS_NM + 1, 0.0)], keep={"a": "t1"}) == {}
