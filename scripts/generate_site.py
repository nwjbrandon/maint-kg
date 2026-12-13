"""Generate the fictional "Terminal X" site (deterministic).

Site -> Levels L1-L3 -> 12 Zones -> Spaces; 6 AHUs (each mapped to an LBNL Brick
model as its type template) with sub-components and points taken from the TTL;
AHU feeds VAVs feeds Zones; a chiller and a boiler feed the AHU coils; 3 vendors,
2 in-house teams; a 24-month timeline.

    uv run python scripts/generate_site.py --seed 42
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from rdflib import Graph, Namespace, RDF

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "lbnl"
OUT = ROOT / "data" / "generated" / "site.json"
BRICK = Namespace("https://brickschema.org/schema/Brick#")

TEMPLATES = {
    "SDAHU": RAW / "SDAHU_ttl" / "LBNL_FDD_Data_Sets_SDAHU_ttl.ttl",
    "DDAHU": RAW / "DDAHU_ttl" / "LBNL_FDD_Data_Sets_DDAHU_ttl.ttl",
}
ORIENT = {
    "N": ("North", ["Gate {l}N-1", "Gate {l}N-2", "North Holdroom {l}"]),
    "E": ("East", ["East Concourse {l}", "Food Court {l}E", "Restrooms {l}E"]),
    "S": ("South", ["Retail {l}S-A", "Retail {l}S-B", "South Corridor {l}"]),
    "W": ("West", ["Lounge {l}W", "Baggage Office {l}W", "West Corridor {l}"]),
}
# AHU -> zones it serves (via its VAVs) and its Brick type template.
AHUS = {
    "AHU-01": ("L1", ["N", "E"], "SDAHU"), "AHU-02": ("L1", ["S", "W"], "DDAHU"),
    "AHU-03": ("L2", ["N", "E"], "SDAHU"), "AHU-04": ("L2", ["S", "W"], "SDAHU"),
    "AHU-05": ("L3", ["N", "E"], "DDAHU"), "AHU-06": ("L3", ["S", "W"], "SDAHU"),
}
# component role -> (suffix, display name, sub-label, Brick classes to look for in the template)
ROLES = {
    "SF": ("Supply Fan", "Fan", "Supply_Fan", ["Supply_Fan", "Fan"]),
    "RF": ("Return Fan", "Fan", "Return_Fan", ["Return_Fan"]),
    "CC": ("Cooling Coil", "Coil", "Chilled_Water_Coil", ["Chilled_Water_Coil"]),
    "HC": ("Heating Coil", "Coil", "Hot_Water_Coil", ["Hot_Water_Coil"]),
    "OAD": ("Outdoor Air Damper", "Damper", "Outside_Damper", ["Outside_Damper"]),
    "RAD": ("Return Air Damper", "Damper", "Return_Damper", ["Return_Damper"]),
    "FLT": ("Filter Bank", "Filter", "Filter", ["Filter"]),
    "OATS": ("OA Temperature Sensor", "Sensor", "Outside_Air_Temperature_Sensor", []),
    "SATS": ("SA Temperature Sensor", "Sensor", "Supply_Air_Temperature_Sensor", []),
}
# Points the templates lack, added so every AHU has the full component set.
SYNTH_POINTS = {
    "HC": [("HWC_VLV", "Valve_Position_Sensor"), ("HWC_VLV_DM", "Valve_Command")],
    "FLT": [("FLT_DP", "Filter_Differential_Pressure_Sensor")],
    "RF": [("RF_SPD", "Speed_Status")],
}
SENSOR_POINTS = {"OATS": ("OA_TEMP", "Outside_Air_Temperature_Sensor"), "SATS": ("SA_TEMP", "Supply_Air_Temperature_Sensor")}


def unit_for(cls: str) -> str:
    c = cls.lower()
    for key, u in [("temperature", "degF"), ("flow", "cfm"), ("static_pressure", "inH2O"), ("differential_pressure", "inH2O"),
                   ("humidity", "%RH"), ("position", "%"), ("command", "%"), ("speed", "%"), ("power", "kW"), ("status", "bool")]:
        if key in c:
            return u
    return ""


def template_points(path: Path) -> dict[str, list[tuple[str, str]]]:
    """Map role -> [(point name, brick class)] from an LBNL Brick model."""
    g = Graph().parse(path)
    cls = {s: str(o).split("#")[1] for s, o in g.subject_objects(RDF.type) if str(o).startswith(str(BRICK))}
    name = lambda n: str(n).split("#")[-1]  # noqa: E731
    out: dict[str, list[tuple[str, str]]] = {r: [] for r in ROLES}
    out["AHU"] = []
    ahu = next(s for s, c in cls.items() if c == "AHU")

    def parts(n, depth=0):
        for p in g.objects(n, BRICK.hasPart):
            yield p
            if depth < 2:
                yield from parts(p, depth + 1)

    for p in [ahu, *parts(ahu)]:
        role = "AHU" if p == ahu else next((r for r, v in ROLES.items() if cls.get(p) in v[3]), None)
        if role == "SF" and "return" in name(p).lower():
            role = "RF"
        if role is None or (role == "SF" and out["SF"]):
            continue
        for pt in g.objects(p, BRICK.hasPoint):
            out[role].append((name(pt), cls.get(pt, "Point")))
    # sensors own their temperature points rather than the AHU
    for role, (pname, _) in SENSOR_POINTS.items():
        out["AHU"] = [x for x in out["AHU"] if x[0] != pname]
    return out


def build(seed: int) -> dict:
    rnd = random.Random(seed)
    tpl = {k: template_points(v) for k, v in TEMPLATES.items()}
    site = {"id": "SITE-TX", "name": "Terminal X", "brick_class": "Site"}
    levels = [{"id": f"LVL-L{i}", "name": f"Level {i}", "short": f"L{i}", "site": "SITE-TX"} for i in (1, 2, 3)]
    zones, spaces = [], []
    for lv in levels:
        n = lv["short"][1]
        for o, (oname, sp_names) in ORIENT.items():
            zid = f"ZONE-L{n}-{o}"
            zones.append({"id": zid, "name": f"L{n} {oname}", "long_name": f"Level {n} {oname}", "level": lv["id"], "orientation": oname})
            for j, sn in enumerate(sp_names, 1):
                spaces.append({"id": f"SPC-L{n}-{o}-{j:02d}", "name": sn.format(l=n), "zone": zid})

    equipment, points = [], []

    def add_points(eq_id: str, pts):
        for pname, pcls in pts:
            points.append({"id": f"{eq_id}.{pname}", "name": pname, "brick_class": pcls, "unit": unit_for(pcls), "equipment": eq_id})

    equipment.append({"id": "CH-01", "name": "Chiller 1", "label": "Equipment", "brick_class": "Chiller", "parent": None,
                      "located_in": "LVL-L1", "feeds": [], "aliases": ["CH-01", "Chiller 1", "CH1"]})
    equipment.append({"id": "BLR-01", "name": "Boiler 1", "label": "Equipment", "brick_class": "Boiler", "parent": None,
                      "located_in": "LVL-L1", "feeds": [], "aliases": ["BLR-01", "Boiler 1", "B1"]})
    add_points("CH-01", [("CHWST", "Chilled_Water_Supply_Temperature_Sensor"), ("CHW_STATUS", "Run_Status")])
    add_points("BLR-01", [("HWST", "Hot_Water_Supply_Temperature_Sensor"), ("HW_STATUS", "Run_Status")])

    for ahu_id, (lv, oris, template) in AHUS.items():
        n = int(ahu_id[-1])
        lvl = f"LVL-{lv}"
        served = [z for z in zones if z["level"] == lvl and z["id"][-1] in oris]
        aliases = [ahu_id, f"AHU-{n}", f"AHU {n}", f"AHU{n}", f"AHU 0{n}", f"Air Handling Unit {n}", f"Air Handling Unit {ahu_id[-2:]}"]
        vavs = []
        for z in served:
            for k in (1, 2):
                vavs.append(f"VAV-{n:02d}-{len(vavs)+1}")
        equipment.append({"id": ahu_id, "name": f"Air Handling Unit {n}", "label": "AHU", "brick_class": "AHU",
                          "template": template, "template_node": "bldg-59#AHU" if template == "SDAHU" else "bldg-59#DDAHU",
                          "parent": None, "located_in": lvl, "feeds": vavs, "aliases": aliases, "serves_zones": [z["id"] for z in served]})
        add_points(ahu_id, tpl[template]["AHU"])
        for role, (dname, label, bcls, _) in ROLES.items():
            eq = f"{ahu_id}-{role}"
            equipment.append({"id": eq, "name": f"{ahu_id} {dname}", "label": label, "brick_class": bcls, "parent": ahu_id,
                              "located_in": lvl, "feeds": [], "aliases": [f"{ahu_id} {dname}", f"AHU {n} {dname.lower()}"]})
            pts = list(tpl[template].get(role, [])) or SYNTH_POINTS.get(role, [])
            if role in SENSOR_POINTS:
                pts = [SENSOR_POINTS[role]]
            add_points(eq, pts)
        for e in equipment:
            if e["id"] in ("CH-01",):
                e["feeds"].append(f"{ahu_id}-CC")
            if e["id"] in ("BLR-01",):
                e["feeds"].append(f"{ahu_id}-HC")
        for i, v in enumerate(vavs):
            z = served[i // 2]
            equipment.append({"id": v, "name": f"VAV {v[4:]}", "label": "VAV", "brick_class": "VAV", "parent": None,
                              "located_in": z["id"], "feeds": [z["id"]], "aliases": [v, f"VAV {v[4:]}", f"VAV box {v[4:]}"]})
            add_points(v, [("ZN_TEMP", "Zone_Air_Temperature_Sensor"), ("DA_CFM", "Supply_Air_Flow_Sensor"),
                           ("DMPR", "Damper_Position_Sensor")])

    vendors = [
        {"id": "VEN-01", "name": "Coolair Mechanical Services", "speciality": "coils, filters, fans"},
        {"id": "VEN-02", "name": "Brightline HVAC Ltd", "speciality": "dampers, actuators, sensors"},
        {"id": "VEN-03", "name": "Polar Controls Pte", "speciality": "BMS and controls"},
    ]
    teams = [{"id": "TEAM-DAY", "name": "Facilities Day Shift"}, {"id": "TEAM-NIGHT", "name": "Facilities Night Shift"}]
    rnd.shuffle(spaces)  # deterministic but not alphabetical, to exercise ordering-independence
    spaces.sort(key=lambda s: s["id"])
    return {"seed": seed, "site": site, "levels": levels, "zones": zones, "spaces": spaces, "equipment": equipment,
            "points": points, "vendors": vendors, "teams": teams,
            "timeline": {"start": "2024-12-01", "end": "2026-11-30"},
            "templates": {k: str(v.relative_to(ROOT)) for k, v in TEMPLATES.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    site = build(a.seed)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(site, indent=1))
    labels = {}
    for e in site["equipment"]:
        labels[e["label"]] = labels.get(e["label"], 0) + 1
    print(f"wrote {OUT.relative_to(ROOT)}: {len(site['zones'])} zones, {len(site['spaces'])} spaces, "
          f"{len(site['equipment'])} equipment {labels}, {len(site['points'])} points")


if __name__ == "__main__":
    main()
