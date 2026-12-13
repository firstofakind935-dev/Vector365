import pytest

from vector365.shared.roles import Role
from vector365.shared.stations import (
    Callsign,
    Coverage,
    Kind,
    Pos,
    parse_callsign,
    sort_top_down,
    validate_connect,
)

# Airports -> FIR. IMLR sits in IRFD's FIR; ISKP has its own FIR; IXXX is outside all FIRs.
AIRPORT_FIR = {"IRFD": "IRFD", "IMLR": "IRFD", "IBTH": "IBTH", "IPPH": "IPPH", "ISKP": "ISKP", "IXXX": None}
NEIGHBOURS = {
    "IRFD": frozenset({"IBTH"}),
    "IBTH": frozenset({"IRFD", "IPPH", "ISKP"}),
    "IPPH": frozenset({"IBTH"}),
    "ISKP": frozenset({"IBTH"}),
}


def cov(*online):
    return Coverage(AIRPORT_FIR, NEIGHBOURS, list(online))


def names(entries):
    return [e.label for e in entries]


# --- parsing ---------------------------------------------------------------

def test_parse_station():
    assert parse_callsign(" irfd_twr ") == Callsign("IRFD_TWR", Kind.STATION, "IRFD", Pos.TWR)


def test_parse_observer_and_supervisor():
    assert parse_callsign("Bob_OBS").kind is Kind.OBSERVER
    assert parse_callsign("SUPER_SUP").kind is Kind.SUPERVISOR


@pytest.mark.parametrize("bad", ["", "IRFD", "IRFD_XYZ", "_TWR", "IR FD_TWR"])
def test_parse_rejects_bad(bad):
    with pytest.raises(ValueError):
        parse_callsign(bad)


# --- coverage --------------------------------------------------------------

def test_unstaffed_position_covered_by_next_above():
    c = cov("IRFD_GND", "IRFD_CTR")
    assert c.covering("IRFD", Pos.DEL) == "IRFD_GND"
    assert c.covering("IRFD", Pos.TWR) == "IRFD_CTR"
    assert c.covering("IRFD", Pos.APP) == "IRFD_CTR"


def test_ground_works_the_apron_unless_there_is_an_apron_controller():
    c = cov("IRFD_GND")
    assert c.covering("IRFD", Pos.APRON) == "IRFD_GND"
    c = cov("IRFD_APRON", "IRFD_GND", "IRFD_TWR")
    assert c.covering("IRFD", Pos.APRON) == "IRFD_APRON"
    assert c.covering("IRFD", Pos.GND) == "IRFD_GND"


def test_apron_controller_never_covers_delivery():
    c = cov("IRFD_APRON", "IRFD_TWR")
    assert c.covering("IRFD", Pos.DEL) == "IRFD_TWR"
    assert c.covering("IRFD", Pos.GND) == "IRFD_TWR"
    assert c.covering("IRFD", Pos.APRON) == "IRFD_APRON"


def test_apron_and_ground_see_each_other():
    c = cov("IRFD_APRON", "IRFD_GND", "IRFD_TWR")
    assert names(c.relevant("IRFD_APRON")) == ["IRFD_TWR", "IRFD_GND"]
    assert "IRFD_APRON" in names(c.relevant("IRFD_GND"))


def test_parse_apron():
    assert parse_callsign("isau_apron") == Callsign("ISAU_APRON", Kind.STATION, "ISAU", Pos.APRON)


def test_fir_positions_shared_across_fir_airports():
    c = cov("IRFD_APP")
    assert c.covering("IMLR", Pos.TWR) == "IRFD_APP"


def test_nothing_above_means_uncovered():
    assert cov("IRFD_DEL").covering("IRFD", Pos.TWR) is None


# --- relevant stations (spec 7.3 examples) ---------------------------------

def test_all_on_ground_sees_del_and_twr():
    c = cov("IRFD_DEL", "IRFD_GND", "IRFD_TWR", "IRFD_APP", "IRFD_CTR")
    assert names(c.relevant("IRFD_GND")) == ["IRFD_TWR", "IRFD_DEL"]
    assert names(c.relevant("IRFD_DEL")) == ["IRFD_APP", "IRFD_GND"]


def test_no_del_no_app_ground_sees_twr_and_ctr():
    c = cov("IRFD_GND", "IRFD_TWR", "IRFD_CTR")
    assert names(c.relevant("IRFD_GND")) == ["IRFD_CTR", "IRFD_TWR"]


def test_no_twr_no_app():
    c = cov("IRFD_DEL", "IRFD_GND", "IRFD_CTR")
    assert names(c.relevant("IRFD_GND")) == ["IRFD_CTR", "IRFD_DEL"]
    assert names(c.relevant("IRFD_DEL")) == ["IRFD_CTR", "IRFD_GND"]


def test_ctr_sees_next_below_and_neighbouring_firs():
    c = cov("IBTH_CTR", "IBTH_TWR", "IPPH_APP", "IRFD_CTR")
    assert names(c.relevant("IBTH_CTR")) == ["IRFD_CTR", "IPPH_APP", "IBTH_TWR", "UNICOM ISKP"]


def test_app_sees_twr_ctr_and_neighbours():
    c = cov("IRFD_APP", "IRFD_TWR", "IRFD_CTR", "IBTH_CTR")
    assert names(c.relevant("IRFD_APP")) == ["IBTH_CTR", "IRFD_CTR", "IRFD_TWR"]


def test_unicom_airport_tower_has_no_tracon():
    c = cov("IXXX_TWR", "IXXX_GND")
    assert names(c.relevant("IXXX_TWR")) == ["IXXX_GND"]


def test_relevant_for_unknown_station_raises():
    with pytest.raises(ValueError):
        cov("IRFD_TWR").relevant("IRFD_GND")


# --- top-down sort ---------------------------------------------------------

def test_sort_top_down_groups_by_fir_ctr_first():
    out = sort_top_down(["IRFD_DEL", "IBTH_TWR", "IRFD_CTR", "IMLR_TWR", "IRFD_GND"], AIRPORT_FIR)
    assert out == ["IBTH_TWR", "IRFD_CTR", "IMLR_TWR", "IRFD_GND", "IRFD_DEL"]


# --- connect validation ----------------------------------------------------

KNOWN = {"IRFD", "IBTH"}


@pytest.mark.parametrize("role,callsign,taken,expected", [
    (Role.CONTROLLER, "IRFD_TWR", set(), None),
    (Role.OBSERVER, "IRFD_TWR", set(), "role_not_allowed"),
    (Role.CONTROLLER, "INOPE_TWR", set(), "unknown_airport"),
    (Role.CONTROLLER, "IRFD_TWR", {"IRFD_TWR"}, "callsign_taken"),
    (Role.CONTROLLER, "nonsense", set(), "bad_callsign"),
    (Role.OBSERVER, "BOB_OBS", set(), None),
    (Role.CONTROLLER, "BOB_SUP", set(), "role_not_allowed"),
    (Role.SUPERVISOR, "BOB_SUP", set(), None),
    (Role.SUPERVISOR, "IBTH_CTR", set(), None),
])
def test_validate_connect(role, callsign, taken, expected):
    assert validate_connect(role, callsign, KNOWN, taken) == expected
