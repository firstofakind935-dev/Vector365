"""Download AutoATC and 24SPY data and write vector365's data files.

Run from the repo root:  .venv/Scripts/python tools/import_autoatc.py

Sources (all public):
- AutoATC (owned by the vector365 author): data/gameFrame.json, data/frequencies.json, data/charts/*.json
- 24SPY by Tiago Murteira (tiaguinho_2009), via AutoATC's converted copy
  monitor/public/365radar/src/data/spy24Data.js - non-commercial licence, see 24SPY-NOTICE.md
Nothing is taken from 24Radar-derived (GPLv3) files.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

REPO = "firstofakind935-dev/AutoATC"
RAW = f"https://raw.githubusercontent.com/{REPO}/HEAD/"
API_CHARTS = f"https://api.github.com/repos/{REPO}/contents/data/charts"
SPY_PATH = "monitor/public/365radar/src/data/spy24Data.js"
NOTICE_PATH = "monitor/public/365radar/src/data/24SPY-NOTICE.md"
OUT = Path(__file__).resolve().parents[1] / "src" / "vector365" / "data"

PX_PER_NM = 24.0
POSITIONS = ("DEL", "APRON", "GND", "TWR", "DEP", "APP", "CTR")
# AutoATC names centres by facility code, not "<ICAO> CTR". FIR id -> centre station.
CENTRE_STATIONS = {
    "IRFD": "IRCC", "ITKO": "IOCC", "IPPH": "IPCC", "IGRV": "IGCC", "ILAR": "ICCC",
    "IZOL": "IZCC", "ISAU": "EGCC", "IBTH": "IBCC", "ISKP": "ISCC",
}
UNICOM_FREQUENCY = "122.800"
# Airfields kept even without a station of their own: ITRN (Training Centre), worked by
# Training Control, which usually rides with Rockford Center.
KEEP_AIRPORTS = {"ITRN"}


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "vector365-data-import"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def parse_js_export(text: str) -> dict:
    body = text[text.index("export default") + len("export default"):].strip()
    return json.loads(body.rstrip(";").strip())


def _nm(points: list[list[float]]) -> list[list[float]]:
    return [[round(x / PX_PER_NM, 4), round(y / PX_PER_NM, 4)] for x, y in points]


def convert_sectors(spy: dict) -> dict:
    firs, tmas, alternates = [], [], []
    for area in spy["areas"]:
        name = area["name"].strip()
        ident, _, label = name.partition(" ")
        points = _nm(area["points"])
        if area["kind"] == "FIR" and label == "FIR":
            firs.append({"id": ident, "points": points})
        elif area["kind"] == "FIR":
            alternates.append({"id": ident, "name": name, "points": points})
        elif area["kind"] == "TMA":
            tmas.append({"id": ident, "points": points})
    return {"firs": firs, "tmas": tmas, "alternate_firs": alternates}


def _heading(text: str) -> int:
    return int(re.sub(r"\D", "", text) or 0) % 360


def convert_airports(spy: dict, charts: dict[str, dict], staffed: set[str] | None = None) -> list[dict]:
    """staffed: airports with at least one station in the frequency list. Others (obscure
    airfields such as Waterloo, Tavaro or Sea Haven) are left out when it's given, except
    KEEP_AIRPORTS."""
    out = []
    for ap in spy["airports"]:
        if staffed is not None and ap["icao"] not in staffed and ap["icao"] not in KEEP_AIRPORTS:
            continue
        chart = charts.get(ap["icao"], {})
        out.append({
            "icao": ap["icao"],
            "name": chart.get("name") or ap["name"],
            "x": round(ap["x"] / PX_PER_NM, 4),
            "y": round(ap["y"] / PX_PER_NM, 4),
            "runways": [
                {"designator": r["designator"], "heading": _heading(r["heading"])}
                for r in chart.get("runways", [])
            ],
        })
    return out


def convert_navaids(spy: dict) -> list[dict]:
    """Waypoints and VORs, in world grid nm."""
    return [{"id": w["id"], "type": w["type"], "x": round(w["x"] / PX_PER_NM, 4), "y": round(w["y"] / PX_PER_NM, 4)}
            for w in spy["waypoints"] if w["type"] in ("waypoint", "vor")]


def convert_stations(freqs: list[dict]) -> dict:
    centre_to_fir = {v: k for k, v in CENTRE_STATIONS.items()}
    stations = []
    for f in freqs:
        code = f["station"].strip()
        if code in centre_to_fir:
            callsign = f"{centre_to_fir[code]}_CTR"
        else:
            parts = code.split()
            if len(parts) != 2 or parts[1] not in POSITIONS:
                continue
            callsign = f"{parts[0]}_{parts[1]}"
        stations.append({"callsign": callsign, "frequency": f["frequency"], "name": f["callsign"]})
    return {"stations": stations, "unicom_frequency": UNICOM_FREQUENCY, "unavailable": unavailable_stations(stations)}


def unavailable_stations(stations: list[dict]) -> list[str]:
    """DEL and GND at tower-only airports (a TWR but neither GND nor DEL in the frequency list):
    not offered in the connect box and refused by the relay."""
    positions: dict[str, set[str]] = {}
    for st in stations:
        icao, _, pos = st["callsign"].rpartition("_")
        positions.setdefault(icao, set()).add(pos)
    return sorted(f"{icao}_{pos}" for icao, have in positions.items()
                  if "TWR" in have and not have & {"GND", "DEL"} for pos in ("DEL", "GND"))


def build_notice(autoatc_notice: str, source_commit: str) -> str:
    licence = autoatc_notice[autoatc_notice.index("# 24SPY License"):]
    return (
        "# 24SPY data notice\n\n"
        "`sectors.json`, `navaids.json` and the airport positions in `airports.json` are derived from **24SPY**:\n\n"
        "- Source: https://github.com/tiaguinho2009/24SPY\n"
        "- Original work by **Tiago Murteira (nickname: tiaguinho_2009)**\n"
        f"- Taken via AutoATC's converted copy, 24SPY commit `{source_commit}`\n\n"
        "**This is a modified copy.** Changes: positions converted from 24SPY map units to "
        "365radar world-map pixels (by AutoATC), then to vector365's world grid in nautical miles "
        "(pixels / 24); only airports, waypoints, VORs and FIR/TMA outlines were taken; FIR outlines named `FIR2` "
        "are stored separately as alternates.\n\n"
        "vector365 is free and must not be used for commercial purposes while it contains this data.\n\n"
        "## The 24SPY licence, in full\n\n" + licence
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    spy = parse_js_export(fetch(RAW + SPY_PATH))
    charts = {}
    for entry in json.loads(fetch(API_CHARTS)):
        if entry["name"].endswith(".json"):
            chart = json.loads(fetch(entry["download_url"]))
            charts[chart["icao"]] = chart
    freqs = json.loads(fetch(RAW + "data/frequencies.json"))
    game_frame = json.loads(fetch(RAW + "data/gameFrame.json"))

    def write(name: str, data) -> None:
        (OUT / name).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {name}")

    write("sectors.json", convert_sectors(spy))
    stations = convert_stations(freqs)
    staffed = {st["callsign"].rpartition("_")[0] for st in stations["stations"]}
    write("airports.json", convert_airports(spy, charts, staffed))
    write("navaids.json", convert_navaids(spy))
    write("stations.json", stations)
    write("game_frame.json", game_frame)
    (OUT / "24SPY-NOTICE.md").write_text(
        build_notice(fetch(RAW + NOTICE_PATH), spy["meta"]["sourceCommit"]), encoding="utf-8")
    print("wrote 24SPY-NOTICE.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
