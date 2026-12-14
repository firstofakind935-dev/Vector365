from vector365.overlay.model import plan_summary


def test_plan_summary_level_dep_arr():
    assert plan_summary({"flight_level": "350", "departing": "IRFD", "arriving": "ITKO"}) == "FL350 IRFD-ITKO"
    assert plan_summary({"flight_level": "FL 80", "departing": "IRFD", "arriving": "ITKO"}) == "FL 80 IRFD-ITKO"
    assert plan_summary({"flight_level": "45", "departing": "IRFD"}) == "FL045 IRFD-?"
    assert plan_summary({"arriving": "IPPH"}) == "?-IPPH"
    assert plan_summary({"flight_level": "35000"}) == "35000"


def test_no_plan_no_line():
    assert plan_summary(None) == "" and plan_summary({}) == ""
