from vector365.shared.flightplan import FlightPlan, normalise_callsign, parse_flight_plan

POST_1 = """Discord: <@1559365738324561979>
Roblox: QuestShard
Callsign: DAL68
Aircraft Type: A359
Stand: 12
Departing: IRFD
Arriving: IPPH
FL: 080
Flight Rules: IFR
Route: RDV"""

POST_2 = """Discord: <@1218509492602277958>
Roblox: METALMETALISCV101
Callsign: MOBIUS 1
Aircraft Type: F22
Stand: 3
Departing: ITKO
Arriving: IPAP
FL: 120
Flight Rules:IFR
Route:Own nav through out the map"""


def test_post_1():
    assert parse_flight_plan(POST_1) == FlightPlan(
        callsign="DAL68", aircraft_type="A359", stand="12", departing="IRFD", arriving="IPPH",
        flight_level="080", flight_rules="IFR", route="RDV", roblox="QuestShard",
        discord_id="1559365738324561979",
    )


def test_post_2_handles_missing_spaces_and_spaced_callsign():
    fp = parse_flight_plan(POST_2)
    assert fp.callsign == "MOBIUS 1"
    assert fp.key == "MOBIUS1"
    assert fp.stand == "3"
    assert fp.flight_rules == "IFR"
    assert fp.route == "Own nav through out the map"


def test_case_markdown_and_extra_lines():
    text = "hey atc!\n**callsign:** dal 5\nAIRCRAFT TYPE : b738\nnotes: be nice\nRoute: A: B"
    fp = parse_flight_plan(text)
    assert fp.callsign == "DAL 5"
    assert fp.aircraft_type == "b738"
    assert fp.route == "A: B"
    assert fp.discord_id is None


def test_no_callsign_is_not_a_flight_plan():
    assert parse_flight_plan("Departing: IRFD\nArriving: IPPH") is None
    assert parse_flight_plan("Callsign:   ") is None
    assert parse_flight_plan("lol") is None


def test_normalise_callsign():
    assert normalise_callsign(" mobius 1 ") == "MOBIUS1"
