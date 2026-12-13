from tools.import_autoatc import (
    convert_airports,
    convert_navaids,
    convert_sectors,
    convert_stations,
    unavailable_stations,
    parse_js_export,
)


def test_parse_js_export_strips_header_and_export():
    text = '// comment\n// more\nexport default {\n "a": [1, 2]\n};\n'
    assert parse_js_export(text) == {"a": [1, 2]}


def test_convert_sectors_splits_fir_tma_and_alternates():
    spy = {"areas": [
        {"name": "IRFD FIR", "kind": "FIR", "points": [[0, 0], [48, 0], [48, 24]]},
        {"name": "IBTH FIR2", "kind": "FIR", "points": [[0, 0], [24, 0], [24, 24]]},
        {"name": "IRFD TMA", "kind": "TMA", "points": [[24, 24], [48, 24], [48, 48]]},
    ]}
    out = convert_sectors(spy)
    assert out["firs"] == [{"id": "IRFD", "points": [[0.0, 0.0], [2.0, 0.0], [2.0, 1.0]]}]
    assert out["tmas"] == [{"id": "IRFD", "points": [[1.0, 1.0], [2.0, 1.0], [2.0, 2.0]]}]
    assert out["alternate_firs"] == [{"id": "IBTH", "name": "IBTH FIR2", "points": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]}]


def test_convert_airports_uses_grid_nm_and_chart_runways():
    spy = {"airports": [{"icao": "IRFD", "name": "Rockford", "x": 48.0, "y": 72.0}]}
    charts = {"IRFD": {"name": "Greater Rockford", "runways": [
        {"designator": "7L", "heading": "067°"}, {"designator": "25R", "heading": "247°"}]}}
    out = convert_airports(spy, charts)
    assert out == [{
        "icao": "IRFD", "name": "Greater Rockford", "x": 2.0, "y": 3.0,
        "runways": [{"designator": "7L", "heading": 67}, {"designator": "25R", "heading": 247}],
    }]


def test_convert_airports_keeps_chart_only_airports_out_and_spy_only_in():
    spy = {"airports": [{"icao": "SHV", "name": "Shv", "x": 24.0, "y": 24.0}]}
    out = convert_airports(spy, {"IXXX": {"name": "Nowhere", "runways": []}})
    assert out == [{"icao": "SHV", "name": "Shv", "x": 1.0, "y": 1.0, "runways": []}]


def test_convert_airports_leaves_out_airfields_without_stations():
    spy = {"airports": [{"icao": "IRFD", "name": "Rockford", "x": 0, "y": 0},
                        {"icao": "OWO", "name": "Waterloo", "x": 0, "y": 0},
                        {"icao": "ITRN", "name": "Training Centre", "x": 0, "y": 0}]}
    assert [a["icao"] for a in convert_airports(spy, {}, staffed={"IRFD"})] == ["IRFD", "ITRN"]


def test_convert_stations_maps_positions_and_centres():
    freqs = [
        {"station": "IRCC", "frequency": "124.850", "callsign": "Rockford Center"},
        {"station": "IRFD APP", "frequency": "120.400", "callsign": "Rockford Approach"},
        {"station": "IRFD DEL", "frequency": "119.250", "callsign": "Rockford Delivery"},
        {"station": "ISAU APRON", "frequency": "130.885", "callsign": "Sauthemptona Apron"},
        {"station": "Shanwick OCC", "frequency": "127.650", "callsign": "Shanwick Oceanic"},
    ]
    out = convert_stations(freqs)
    assert out["stations"] == [
        {"callsign": "IRFD_CTR", "frequency": "124.850", "name": "Rockford Center"},
        {"callsign": "IRFD_APP", "frequency": "120.400", "name": "Rockford Approach"},
        {"callsign": "IRFD_DEL", "frequency": "119.250", "name": "Rockford Delivery"},
        {"callsign": "ISAU_APRON", "frequency": "130.885", "name": "Sauthemptona Apron"},
    ]   # oceanic (Shanwick/Gander) still left out
    assert out["unicom_frequency"] == "122.800"
    assert out["unavailable"] == []        # no tower-only airport in this list


def test_convert_navaids_keeps_waypoints_and_vors_in_grid_nm():
    spy = {"waypoints": [
        {"id": "ENDER", "type": "waypoint", "x": 48, "y": 24},
        {"id": "RFD", "type": "vor", "x": 24, "y": 72},
        {"id": "ODD", "type": "airport", "x": 0, "y": 0},
    ]}
    assert convert_navaids(spy) == [
        {"id": "ENDER", "type": "waypoint", "x": 2.0, "y": 1.0},
        {"id": "RFD", "type": "vor", "x": 1.0, "y": 3.0},
    ]


def test_tower_only_airports_get_no_ground_or_delivery():
    st = [{"callsign": c} for c in ("IRFD_TWR", "IRFD_GND", "ILKL_TWR", "ILAR_TWR", "ILAR_GND", "ISAU_TWR",
                                    "ISAU_APRON", "IRFD_CTR")]
    # ILAR has GND (no DEL): not tower-only. ISAU's apron doesn't count as ground.
    assert unavailable_stations(st) == ["ILKL_DEL", "ILKL_GND", "ISAU_DEL", "ISAU_GND"]
