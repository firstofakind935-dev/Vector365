from vector365.overlay.settings import Settings, box_key


def test_home_fields_round_trip(tmp_path):
    p = tmp_path / "s.json"
    s = Settings()
    s.spots["IRFD_TWR"] = (12.5, -3.0)
    s.spans[box_key((10, 20, 800, 600))] = 40.0
    s.wheel_factor = 1.3
    s.save(p)
    t = Settings.load(p)
    assert t.spots == {"IRFD_TWR": (12.5, -3.0)}
    assert t.spans == {"800x600": 40.0}
    assert t.wheel_factor == 1.3


def test_old_file_without_home_fields_loads(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"token": "x"}', encoding="utf-8")
    t = Settings.load(p)
    assert t.spots == {} and t.spans == {} and t.wheel_factor is None


def test_span_for_matches_near_box_sizes():
    s = Settings()
    s.spans = {"1099x1055": 17.6, "800x600": 12.0}
    assert s.span_for((0, 0, 1100, 1054)) == 17.6
    assert s.span_for((0, 0, 1000, 900)) is None
    assert s.span_for(None) is None
