"""Generate synthetic incident reports, work orders, SOPs and alarms with known ground truth.

The LBNL fault list (data/processed/lbnl_faults.json) is the causal source of truth.
Outputs:
  data/generated/incidents/IR-xxxx.md (and ~15 as .pdf only)
  data/generated/sops/SOP-1xx-vN.md
  data/generated/work_orders.csv, data/generated/alarms.csv
  data/ground_truth/links.json

Narratives come from varied templates by default. With --llm (and ANTHROPIC_API_KEY set)
Claude rewrites each narrative from the same structured brief (prompt: kg/prompts/generate_incident.md).
The ground-truth incident/fault IDs never appear in document text; only identifiers a real
report would carry (report number, WO number) do.

    uv run python scripts/generate_docs.py --seed 42 [--llm]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
GEN = ROOT / "data" / "generated"
GT = ROOT / "data" / "ground_truth"
FMT = "%Y-%m-%d %H:%M"

# ---------------------------------------------------------------- fault knowledge
SIGNATURE = {  # failure mode -> (component role, point brick class, alarm kind)
    "FM-OAT-BIAS": ("OATS", "Outside_Air_Temperature_Sensor", "SENSOR_DEVIATION"),
    "FM-SAT-BIAS": ("SATS", "Supply_Air_Temperature_Sensor", "SENSOR_DEVIATION"),
    "FM-OAD-STUCK": ("OAD", "Damper_Position_Sensor", "CMD_FEEDBACK_MISMATCH"),
    "FM-CCV-LEAK": ("CC", "Valve_Position_Sensor", "VALVE_LEAK_SUSPECT"),
    "FM-CCV-STUCK": ("CC", "Valve_Position_Sensor", "CMD_FEEDBACK_MISMATCH"),
    "FM-HCV-LEAK": ("HC", "Valve_Position_Sensor", "VALVE_LEAK_SUSPECT"),
    "FM-HCV-STUCK": ("HC", "Valve_Position_Sensor", "CMD_FEEDBACK_MISMATCH"),
}
SEVERITY_TEXT = {
    "FM-OAT-BIAS": ["+2°C", "+4°C", "-2°C", "-4°C", "about 3 degrees"],
    "FM-SAT-BIAS": ["+2°C", "+4°C", "-2°C", "-4°C", "roughly 5°F"],
    "FM-OAD-STUCK": ["minimum position (~10%)", "about 25% open", "about 75% open", "fully open"],
    "FM-CCV-LEAK": ["~10%", "~25%", "~40%", "~50%"],
    "FM-CCV-STUCK": ["10%", "25%", "50%", "75%"],
    "FM-HCV-LEAK": ["0.4 GPM", "1.0 GPM", "2.0 GPM"],
    "FM-HCV-STUCK": ["50%", "fully open"],
}
SYMPTOMS = {
    "SYM-ZONE-HOT": ["occupants complained it was too warm", "zone temps crept up to 78-79°F", "hot complaints came in from {space}"],
    "SYM-ZONE-COLD": ["passengers reported the area felt cold", "zone temps dropped to around 66°F", "cold complaints from {space}"],
    "SYM-SAT-HIGH": ["supply air temp was running high (~62°F against a 55°F setpoint)", "SAT sat well above setpoint"],
    "SYM-SAT-LOW": ["supply air temp stayed below setpoint even with cooling commanded off", "SAT pulled down to about 50°F"],
    "SYM-HUMID": ["the space felt humid and stuffy", "zone RH was above 65%"],
    "SYM-ENERGY": ["chilled/hot water use jumped on the energy dashboard", "the meter showed abnormal coil water consumption"],
    "SYM-ECON": ["the economiser was not behaving as expected", "mixed air temp did not track outside air the way it should"],
    "SYM-SIMUL": ["heating and cooling were both active at the same time", "the BMS flagged simultaneous heating and cooling"],
    "SYM-SENSOR": ["the BMS reading disagreed with a handheld thermometer by a few degrees", "the sensor value did not match the spot check"],
    "SYM-CO2": ["CO2 was elevated in the holdroom", "the air felt stale, as if little fresh air was coming in"],
}
SYMPTOM_NAMES = {
    "SYM-ZONE-HOT": "Zone too warm", "SYM-ZONE-COLD": "Zone too cold", "SYM-SAT-HIGH": "Supply air temperature high",
    "SYM-SAT-LOW": "Supply air temperature low", "SYM-HUMID": "High humidity", "SYM-ENERGY": "Abnormal energy/water use",
    "SYM-ECON": "Economiser malfunction", "SYM-SIMUL": "Simultaneous heating and cooling",
    "SYM-SENSOR": "Sensor reading mismatch", "SYM-CO2": "High CO2 / low ventilation",
}
FM_SYMPTOMS = {
    "FM-OAT-BIAS": [["SYM-ECON", "SYM-SENSOR"], ["SYM-ENERGY", "SYM-ZONE-HOT", "SYM-ZONE-COLD"]],
    "FM-SAT-BIAS": [["SYM-SENSOR"], ["SYM-ZONE-COLD", "SYM-ZONE-HOT", "SYM-ENERGY"]],
    "FM-OAD-STUCK": [["SYM-ECON"], ["SYM-CO2", "SYM-ZONE-HOT", "SYM-ENERGY"]],
    "FM-CCV-LEAK": [["SYM-SAT-LOW"], ["SYM-ZONE-COLD", "SYM-ENERGY", "SYM-SIMUL"]],
    "FM-CCV-STUCK": [["SYM-SAT-HIGH"], ["SYM-ZONE-HOT", "SYM-HUMID"]],
    "FM-HCV-LEAK": [["SYM-ZONE-HOT"], ["SYM-SIMUL", "SYM-ENERGY"]],
    "FM-HCV-STUCK": [["SYM-ZONE-HOT", "SYM-SAT-HIGH"], ["SYM-SIMUL", "SYM-ENERGY"]],
}
STATED = {
    "FM-OAT-BIAS": ["the outdoor air temperature sensor was reading off by {sev} (sensor bias), which misled the economiser logic",
                    "a faulty outside air temp sensor, out of calibration by {sev}", "OAT sensor drift of {sev}"],
    "FM-SAT-BIAS": ["the supply air temperature sensor was biased by {sev}", "the SAT sensor had drifted out of calibration ({sev})",
                    "a discharge air temperature sensor reading {sev} off"],
    "FM-OAD-STUCK": ["the outdoor air damper was stuck at {sev}", "a seized OA damper actuator: the damper was jammed at {sev}",
                     "the outside air damper linkage had seized, leaving the damper stuck at {sev}"],
    "FM-CCV-LEAK": ["the chilled water valve was passing ({sev} leak-by) when commanded shut", "the cooling coil valve was not seating and leaking through at {sev}",
                    "a leaking CHW valve on the cooling coil ({sev})"],
    "FM-CCV-STUCK": ["the cooling coil valve was stuck at {sev} open", "the CHW valve actuator had seized with the valve stuck at {sev}",
                     "a stuck chilled water valve (held at {sev})"],
    "FM-HCV-LEAK": ["the heating coil valve was letting by ({sev}) when closed", "a passing hot water valve on the heating coil, about {sev}",
                    "heating coil valve leak-through of roughly {sev}"],
    "FM-HCV-STUCK": ["the heating coil valve was stuck {sev}", "the HW valve actuator was stuck, holding the valve {sev}",
                     "a jammed heating valve ({sev})"],
}
STATED_FRAMES = ["Root cause: {c}.", "Cause: {c}.", "Vendor finding: {c}.", "Technician's diagnosis: {c}.",
                 "Confirmed on inspection: {c}."]
IMPLIED = {
    "FM-OAT-BIAS": "The BMS outside air temperature was several degrees away from the airport weather station reading at the same time.",
    "FM-SAT-BIAS": "A handheld probe in the discharge duct read about {sev} different from the BMS supply air point.",
    "FM-OAD-STUCK": "When the OA damper was stroked from 0 to 100% from the BMS, the position feedback did not move.",
    "FM-CCV-LEAK": "CHW valve feedback showed 0% yet the air leaving the cooling coil was still about 10°F colder than the mixed air.",
    "FM-CCV-STUCK": "The CHW valve feedback stayed at about {sev} no matter what the BMS commanded.",
    "FM-HCV-LEAK": "The HW valve was commanded to 0% but the air leaving the heating coil was still warm.",
    "FM-HCV-STUCK": "During a stroke test the HW valve did not respond to command changes.",
}
UNKNOWN_CAUSE = ["Cause not determined. Conditions returned to normal after an AHU reset; continue to monitor.",
                 "Under investigation. Nothing obvious found on site.", "Unknown at time of report.",
                 "No fault found on attendance. Monitoring."]
CM_TEXT = {
    "FM-OAT-BIAS": ["oat snsr reading off - rplc snsr", "chk oat sensor vs ref, adj offset", "oa temp sensor faulty rplc + cal"],
    "FM-SAT-BIAS": ["sat snsr drift - rplc", "cal sat sensor, offset corrected", "disch air temp sensor rplc"],
    "FM-OAD-STUCK": ["oa dmpr stuck - rplc actr", "oa dmpr linkage seized, freed + lube", "oad actuator fail rplc, stroke test ok"],
    "FM-CCV-LEAK": ["ccv passing @0% - rplc valve seat", "chw valve leak by, rplc valve", "cc valve not seating - rebuild"],
    "FM-CCV-STUCK": ["ccv stuck - freed + exercised", "chw valve actr seized rplc", "cc valve stuck part open rplc actr"],
    "FM-HCV-LEAK": ["hcv letting by - rplc seat", "hw valve passing rplc", "htg coil valve leak rebuild"],
    "FM-HCV-STUCK": ["hcv stuck - rplc actr", "hw valve jammed freed + exercised", "htg valve actr fail rplc"],
    None: ["investigate zone temp complaint, reset ahu, monitor", "attend ahu alarm, nff", "chk ahu op after complaint, no fault found"],
}
PM_TEXT = {
    "filter": ["rplc filt", "pm qtr filt chg ok", "replaced pre filt + bag filt", "flt chg, dp ok after"],
    "coil": ["cln cc fins", "coil wash cc + hc", "chem clean cooling coil, drain pan cln"],
    "damper": ["chk oa dmpr actr, lube linkage", "pm dampers - stroke test ok", "insp oa/ra dmpr, adj linkage"],
    "sensor": ["cal sat snsr", "chk oat sensor vs ref", "sensor cal - sat/oat ok"],
    "valve": ["exercise ccv/hcv, chk actr", "valve actr pm - stroke ok", "chk chw valve actr, adj"],
    "inspection": ["insp ahu - no defects", "belt tension chk, ok", "monthly insp ahu, minor noise sf", "insp ahu - drain pan ok"],
    "plant": ["chiller insp - ok", "boiler insp, burner cln", "plant rounds - no issue"],
}
OTHER_CM = [("SF", "sf belt squeal - rplc belt"), ("FLT", "flt dp hi - chg early"), ("RF", "rf vfd fault reset"),
            ("SF", "sf bearing noise - grease"), ("VAV", "vav dmpr actr fail rplc"), ("VAV", "vav reheat valve stuck freed")]
REPORTERS = ["J. Tan", "M. Okafor", "S. Rahman", "L. Fischer", "A. Kowalski", "R. Mendes", "K. Lim", "D. Novak", "P. Haddad", "T. Ng"]
OPENERS = ["At {time} the BMS operator raised an alert for {ref}.", "Day shift attended {ref} at {time} after a call from terminal ops.",
           "{Ref} was reported at {time} following occupant complaints.", "Around {time}, {ref} was flagged during routine rounds.",
           "Night shift picked up an issue with {ref} at {time}."]

# --------------------------------------------------------------------------- SOPs
SOPS = {
    "SOP-101": {"fm": "FM-OAT-BIAS", "title": "Response to Outdoor Air Temperature Sensor Fault", "v2": "2025-07-01",
                "steps": ["Acknowledge the BMS alarm and record OA temperature, mixed air temperature and damper positions.",
                          "Compare the BMS OA temperature with the site weather station or a calibrated handheld probe.",
                          "If the difference exceeds 1.5°C, place the economiser in fixed minimum-OA mode.",
                          "Inspect sensor wiring, housing and radiation shield for damage or direct sun exposure.",
                          "Recalibrate or replace the sensor; record the as-found and as-left readings.",
                          "Return the economiser to auto and verify mixed air temperature control for 30 minutes.",
                          "Raise a CM work order and close the incident with readings attached."],
                "v2_change": (2, "If the difference exceeds 1.0°C, place the economiser in fixed minimum-OA mode and notify the BMS contractor.")},
    "SOP-102": {"fm": "FM-SAT-BIAS", "title": "Response to Supply Air Temperature Sensor Fault",
                "steps": ["Acknowledge the alarm and trend supply air temperature against setpoint for the last 24 hours.",
                          "Measure discharge air temperature with a calibrated probe at the sensor location.",
                          "If the difference exceeds 1°C, switch the cooling valve loop to a fixed position under supervision.",
                          "Apply lockout/tagout (SOP-112) before opening the duct access panel.",
                          "Recalibrate or replace the sensor and record as-found/as-left values.",
                          "Restore automatic control and confirm SAT holds setpoint within ±1°C.",
                          "Raise a CM work order and close the incident."]},
    "SOP-103": {"fm": "FM-OAD-STUCK", "title": "Response to Outdoor Air Damper Stuck", "v2": "2025-10-01",
                "steps": ["Acknowledge the alarm and record damper command and feedback.",
                          "Stroke the OA damper 0-100% from the BMS and observe the feedback.",
                          "Apply lockout/tagout (SOP-112) on the AHU before accessing the damper.",
                          "Inspect actuator, linkage and blades; free and lubricate the linkage where possible.",
                          "Replace the actuator if it does not respond to a direct signal.",
                          "Verify minimum outdoor airflow and CO2 levels in served zones after repair.",
                          "Raise a CM work order and close the incident."],
                "v2_change": (5, "Verify minimum outdoor airflow with a flow hood measurement and CO2 below 1000 ppm in served zones after repair.")},
    "SOP-104": {"fm": "FM-CCV-LEAK", "title": "Response to Cooling Coil Valve Leak-Through",
                "steps": ["Acknowledge the alarm and record valve command, feedback and coil entering/leaving air temperatures.",
                          "Command the CHW valve to 0% and measure the air temperature drop across the coil.",
                          "If the drop exceeds 3°F with the valve closed, isolate the coil using the manual isolation valves.",
                          "Apply lockout/tagout (SOP-112) and drain the coil section as required.",
                          "Inspect and rebuild the valve seat or replace the valve body.",
                          "Restore the coil and confirm no temperature drop at 0% command.",
                          "Raise a CM work order and close the incident."]},
    "SOP-105": {"fm": "FM-CCV-STUCK", "title": "Response to Cooling Coil Valve Stuck", "v2": "2026-01-15",
                "steps": ["Acknowledge the alarm and record valve command and feedback.",
                          "Stroke the CHW valve 0-100% from the BMS and observe the feedback and coil leaving air temperature.",
                          "Apply lockout/tagout (SOP-112) before working on the actuator.",
                          "Inspect the actuator and stem; free and exercise the valve manually.",
                          "Replace the actuator if it fails to drive the valve.",
                          "Confirm the supply air temperature returns to setpoint in auto.",
                          "Raise a CM work order and close the incident."],
                "v2_change": (3, "Inspect the actuator and stem; exercise the valve manually through three full strokes and check for stem scoring.")},
    "SOP-106": {"fm": "FM-HCV-LEAK", "title": "Response to Heating Coil Valve Leak-Through",
                "steps": ["Acknowledge the alarm and record heating valve command and coil leaving air temperature.",
                          "Command the HW valve to 0% and check for a temperature rise across the heating coil.",
                          "If the rise exceeds 3°F, isolate the heating coil.",
                          "Apply lockout/tagout (SOP-112).",
                          "Rebuild the valve seat or replace the valve.",
                          "Confirm no temperature rise at 0% command and no simultaneous heating and cooling.",
                          "Raise a CM work order and close the incident."]},
    "SOP-107": {"fm": "FM-HCV-STUCK", "title": "Response to Heating Coil Valve Stuck", "v2": "2026-04-01",
                "steps": ["Acknowledge the alarm and record heating valve command and feedback.",
                          "Stroke the HW valve from the BMS and observe the feedback.",
                          "Apply lockout/tagout (SOP-112) before working on the actuator.",
                          "Free and exercise the valve; replace the actuator if it does not drive.",
                          "Confirm zone temperatures return to the occupied band.",
                          "Raise a CM work order and close the incident."],
                "v2_change": (4, "Confirm zone temperatures return to the occupied band (70-75°F) for two hours, and check the boiler supply temperature.")},
    "SOP-110": {"fm": None, "title": "AHU Alarm Triage (General)",
                "steps": ["Acknowledge the alarm in the BMS within 15 minutes.", "Check the AHU status, mode and recent trends.",
                          "Walk the served zones and record occupant complaints.", "Escalate to the relevant fault procedure if a component fault is identified.",
                          "If no fault is found, reset and monitor for 24 hours.", "Record findings in the incident report."]},
    "SOP-111": {"fm": None, "title": "AHU Filter Replacement (Planned Maintenance)",
                "steps": ["Apply lockout/tagout (SOP-112).", "Record filter differential pressure before replacement.",
                          "Replace pre-filters and bag filters with the specified grade.", "Check seals and frames for bypass.",
                          "Restart the AHU and record the clean-filter differential pressure.", "Close the PM work order."]},
    "SOP-112": {"fm": None, "title": "Lockout/Tagout for AHU Maintenance",
                "steps": ["Notify terminal operations of the planned shutdown.", "Stop the AHU from the BMS and switch to hand-off.",
                          "Isolate and lock the local isolator; attach a personal tag.", "Verify zero energy: fans stopped, no voltage.",
                          "On completion, remove locks, return to auto and notify operations."]},
}
V1_EFFECTIVE = "2024-06-01"
FM_NAMES = {}


def sop_versions() -> list[dict]:
    out = []
    for sid, s in SOPS.items():
        v1 = {"id": f"{sid}-v1", "family": sid, "version": 1, "fm": s["fm"], "title": s["title"], "steps": s["steps"],
              "effective_from": V1_EFFECTIVE, "effective_to": s.get("v2"), "supersedes": None}
        out.append(v1)
        if s.get("v2"):
            steps = list(s["steps"])
            i, txt = s["v2_change"]
            steps[i] = txt
            out.append({"id": f"{sid}-v2", "family": sid, "version": 2, "fm": s["fm"], "title": s["title"], "steps": steps,
                        "effective_from": s["v2"], "effective_to": None, "supersedes": f"{sid}-v1"})
    return out


def sop_in_force(fm: str | None, ts: str, versions: list[dict]) -> dict | None:
    d = ts[:10]
    for v in versions:
        if v["fm"] == fm and v["effective_from"] <= d and (v["effective_to"] is None or d < v["effective_to"]):
            return v
    return None


def sop_markdown(v: dict) -> str:
    fm = FM_NAMES.get(v["fm"], "General AHU operation (no specific fault)")
    lines = [f"# {v['family']}: {v['title']}", "",
             f"**Document ID:** {v['family']}", f"**Version:** {v['version']}", f"**Effective date:** {v['effective_from']}"]
    if v["supersedes"]:
        lines.append(f"**Supersedes:** {v['family']} version 1")
    lines += ["**Applicable equipment:** All air handling units at Terminal X (AHU-01 to AHU-06) and their components",
              f"**Applies to fault:** {fm}", "**Owner:** Facilities Engineering", "",
              "## 1. Purpose", f"To give a consistent, safe response when {fm.lower() if v['fm'] else 'an AHU alarm or complaint is raised'}.", "",
              "## 2. Safety", "Work on energised equipment is prohibited. Follow SOP-112 (Lockout/Tagout) where the procedure requires access to the unit.", "",
              "## 3. Procedure"]
    lines += [f"{i}. {s}" for i, s in enumerate(v["steps"], 1)]
    lines += ["", "## 4. Records", "Attach BMS trends, readings and the work order number to the incident report."]
    if v["version"] == 2:
        lines += ["", "## 5. Revision history", f"- Version 2 ({v['effective_from']}): revised step {SOPS[v['family']]['v2_change'][0] + 1}.",
                  f"- Version 1 ({V1_EFFECTIVE}): initial issue."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- helpers
def rdate(rnd, start: datetime, end: datetime) -> datetime:
    return start + timedelta(seconds=rnd.randint(0, int((end - start).total_seconds())))


def asset_refs(ahu: dict, zones: dict, rnd) -> tuple[str, str]:
    """Return (style, reference text). Deliberately inconsistent."""
    n = int(ahu["id"][-1])
    zone = zones[rnd.choice(ahu["serves_zones"])]
    lvl = zone["id"].split("-")[1]
    styles = [
        ("registered", rnd.choice([f"AHU-0{n}", f"AHU {n}", f"AHU-{n}", f"AHU{n}", f"AHU 0{n}"]), 45),
        ("unregistered", rnd.choice([f"AH-{n}", f"air handler #{n}", f"AHU no. {n}", f"A.H.U. {n}", f"unit {n}"]), 18),
        ("descriptive", rnd.choice([f"the air handler serving {lvl} {zone['orientation'].lower()}",
                                    f"the {lvl} {zone['orientation'].lower()} AHU",
                                    f"the AHU on level {lvl[1]} that serves the {zone['orientation']} side",
                                    f"the air handler feeding {zone['long_name']}"]), 32),
        ("ambiguous", rnd.choice([f"one of the level {lvl[1]} air handlers", f"the {lvl} AHU"]), 5),
    ]
    style, text, _ = rnd.choices(styles, weights=[s[2] for s in styles])[0]
    return style, text


def render_pdf(md: str, path: Path):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    ss = getSampleStyleSheet()
    flow = []
    for line in md.splitlines():
        esc = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        esc = esc.replace("**", "")
        if line.startswith("# "):
            flow.append(Paragraph(esc[2:], ss["Title"]))
        elif line.startswith("## "):
            flow.append(Paragraph(esc[3:], ss["Heading2"]))
        elif line.strip():
            flow.append(Paragraph(esc, ss["BodyText"]))
        else:
            flow.append(Spacer(1, 6))
    SimpleDocTemplate(str(path), pagesize=A4, title=path.stem).build(flow)


# ---------------------------------------------------------------- main build
def build(seed: int, use_llm: bool):
    rnd = random.Random(seed)
    site = json.loads((GEN / "site.json").read_text())
    faults = json.loads((ROOT / "data" / "processed" / "lbnl_faults.json").read_text())
    FM_NAMES.update({k: v["name"] for k, v in faults["failure_modes"].items()})
    eq = {e["id"]: e for e in site["equipment"]}
    zones = {z["id"]: z for z in site["zones"]}
    spaces_by_zone: dict[str, list] = {}
    for s in site["spaces"]:
        spaces_by_zone.setdefault(s["zone"], []).append(s)
    pts_by_eq: dict[str, list] = {}
    for p in site["points"]:
        pts_by_eq.setdefault(p["equipment"], []).append(p)
    ahus = [e for e in site["equipment"] if e["label"] == "AHU"]
    start = datetime.fromisoformat(site["timeline"]["start"])
    end = datetime.fromisoformat(site["timeline"]["end"]) + timedelta(hours=23)
    versions = sop_versions()

    # ---- plan incidents
    ahu_w = {"AHU-01": 10, "AHU-02": 9, "AHU-03": 16, "AHU-04": 9, "AHU-05": 8, "AHU-06": 8}
    fm_w = {"FM-CCV-LEAK": 10, "FM-CCV-STUCK": 10, "FM-OAD-STUCK": 12, "FM-SAT-BIAS": 9, "FM-OAT-BIAS": 8, "FM-HCV-LEAK": 6, "FM-HCV-STUCK": 5}
    ahu_list = [a for a, n in ahu_w.items() for _ in range(n)]
    fm_list = [f for f, n in fm_w.items() for _ in range(n)]
    disc = ["stated"] * 36 + ["implied"] * 15 + ["unknown"] * 9
    for lst in (ahu_list, fm_list, disc):
        rnd.shuffle(lst)
    times = sorted(rdate(rnd, start + timedelta(days=20), end - timedelta(days=7)).replace(hour=rnd.choice(range(6, 22)), minute=rnd.randrange(60))
                   for _ in range(60))
    incidents = []
    for i, ts in enumerate(times):
        incidents.append({"id": f"INC-{i+1:04d}", "doc_id": f"DOC-IR-{i+1:04d}", "report_no": f"IR-{i+1:04d}", "ts": ts, "asset": ahu_list[i],
                          "fm": fm_list[i], "disclosure": disc[i], "sev_text": rnd.choice(SEVERITY_TEXT[fm_list[i]]),
                          "severity": rnd.choices(["Low", "Medium", "High", "Critical"], [15, 25, 15, 5])[0]})

    # ---- work orders
    wos = []

    def add_wo(asset, wtype, opened, dur_h, who, text, prio, **extra):
        closed = opened + timedelta(hours=dur_h)
        wos.append({"asset_id": asset, "wo_type": wtype, "opened": opened, "closed": closed if closed < end else None,
                    "assigned_to": who, "priority": prio, "text": text, **extra})

    for a in ahus:
        for y in (2024, 2025, 2026):
            for m in range(1, 13):
                d0 = datetime(y, m, 1)
                if not (start <= d0 <= end):
                    continue
                day = lambda: d0.replace(day=rnd.randint(1, 27), hour=rnd.choice([7, 8, 9, 10, 13, 14]), minute=rnd.choice([0, 15, 30, 45]))  # noqa: E731
                if m in (3, 6, 9, 12):
                    add_wo(f"{a['id']}-FLT", "PM", day(), rnd.uniform(2, 6), rnd.choice(["VEN-01", "VEN-01", "TEAM-DAY"]), rnd.choice(PM_TEXT["filter"]), "P4")
                if m in (4, 10):
                    add_wo(f"{a['id']}-CC", "PM", day(), rnd.uniform(4, 9), "VEN-01", rnd.choice(PM_TEXT["coil"]), "P4")
                if m in (2, 8):
                    add_wo(f"{a['id']}-OAD", "PM", day(), rnd.uniform(2, 5), "VEN-02", rnd.choice(PM_TEXT["damper"]), "P4")
                if m == 5:
                    add_wo(f"{a['id']}-{rnd.choice(['SATS', 'OATS'])}", "PM", day(), rnd.uniform(1, 3), rnd.choice(["VEN-02", "VEN-03"]), rnd.choice(PM_TEXT["sensor"]), "P4")
                if m % 2 == 1:
                    add_wo(a["id"], "INSP", day(), rnd.uniform(1, 2), rnd.choice(["TEAM-DAY", "TEAM-NIGHT"]), rnd.choice(PM_TEXT["inspection"]), "P4")
    for plant in ("CH-01", "BLR-01"):
        for k in range(4):
            add_wo(plant, "INSP", rdate(rnd, start, end), rnd.uniform(2, 6), "VEN-01", rnd.choice(PM_TEXT["plant"]), "P4")
    # planted pattern: PMs on the faulty component shortly before ~1/3 of incidents, mostly by VEN-02
    planted = rnd.sample(incidents, 20)
    for inc in planted:
        role = SIGNATURE[inc["fm"]][0]
        kind = {"OATS": "sensor", "SATS": "sensor", "OAD": "damper", "CC": "valve", "HC": "valve"}[role]
        opened = inc["ts"] - timedelta(days=rnd.uniform(2, 12))
        add_wo(f"{inc['asset']}-{role}", "PM", opened, rnd.uniform(1, 4), rnd.choices(["VEN-02", "VEN-01", "VEN-03"], [75, 15, 10])[0],
               rnd.choice(PM_TEXT[kind]), "P4", planted_for=inc["id"])
    # corrective WOs resolving incidents
    for inc in incidents:
        if rnd.random() < 0.85:
            role = SIGNATURE[inc["fm"]][0]
            asset = f"{inc['asset']}-{role}" if rnd.random() < 0.6 else inc["asset"]
            who = {"OATS": "VEN-02", "SATS": "VEN-02", "OAD": "VEN-02", "CC": "VEN-01", "HC": "VEN-01"}[role]
            who = who if rnd.random() < 0.7 else rnd.choice(["TEAM-DAY", "TEAM-NIGHT", "VEN-03"])
            text = rnd.choice(CM_TEXT[inc["fm"] if inc["disclosure"] != "unknown" else None])
            add_wo(asset, "CM", inc["ts"] + timedelta(hours=rnd.uniform(0.3, 36)), rnd.uniform(4, 120), who, text,
                   {"Critical": "P1", "High": "P2"}.get(inc["severity"], "P3"), resolves=inc["id"])
    for _ in range(16):
        role, text = rnd.choice(OTHER_CM)
        a = rnd.choice(ahus)["id"]
        asset = rnd.choice(a and [e for e in eq if e.startswith(f"VAV-{a[-2:]}")]) if role == "VAV" else f"{a}-{role}"
        add_wo(asset, "CM", rdate(rnd, start, end), rnd.uniform(2, 48), rnd.choice(["TEAM-DAY", "TEAM-NIGHT", "VEN-01"]), text, "P3")
    wos.sort(key=lambda w: w["opened"])
    for i, w in enumerate(wos):
        w["id"] = f"WO-{10001 + i}"
    by_resolves = {w["resolves"]: w for w in wos if w.get("resolves")}

    # ---- alarms
    alarms = []
    for inc in incidents:
        inc["alarm_pre"] = rnd.random() < 0.75
        if inc["alarm_pre"]:
            role, pcls, kind = SIGNATURE[inc["fm"]]
            comp = f"{inc['asset']}-{role}"
            pt = next((p for p in pts_by_eq[comp] if p["brick_class"] == pcls), pts_by_eq[comp][0])
            for _ in range(rnd.randint(1, 3)):
                alarms.append({"ts": inc["ts"] - timedelta(minutes=rnd.randint(8, 115)), "point_id": pt["id"], "kind": kind,
                               "priority": rnd.choice(["2", "3"]), "for_incident": inc["id"]})
    all_pts = [p for p in site["points"] if not p["equipment"].startswith(("CH-", "BLR-"))]
    noise_kinds = ["HIGH_LIMIT", "LOW_LIMIT", "COMM_LOSS", "SENSOR_DEVIATION", "CMD_FEEDBACK_MISMATCH", "HIGH_LIMIT", "LOW_LIMIT"]
    while len(alarms) < 500:
        alarms.append({"ts": rdate(rnd, start, end), "point_id": rnd.choice(all_pts)["id"], "kind": rnd.choice(noise_kinds),
                       "priority": rnd.choice(["3", "4", "4"]), "for_incident": None})
    alarms.sort(key=lambda a: a["ts"])
    for i, a in enumerate(alarms):
        a["id"] = f"ALM-{i+1:05d}"

    # ---- incident documents
    (GEN / "incidents").mkdir(parents=True, exist_ok=True)
    (GEN / "sops").mkdir(parents=True, exist_ok=True)
    for f in list((GEN / "incidents").glob("*")) + list((GEN / "sops").glob("*")):
        f.unlink()
    pdf_ids = set(i["id"] for i in rnd.sample(incidents, 15))
    vendors = {v["id"]: v["name"] for v in site["vendors"]} | {t["id"]: t["name"] for t in site["teams"]}
    gt_inc = []
    for inc in incidents:
        ahu = eq[inc["asset"]]
        style, ref = asset_refs(ahu, zones, rnd)
        zone = zones[rnd.choice(ahu["serves_zones"])]
        space = rnd.choice(spaces_by_zone[zone["id"]])
        fm, sev = inc["fm"], inc["sev_text"]
        p, s = FM_SYMPTOMS[fm]
        syms = [rnd.choice(p)]
        for x in rnd.sample(s, k=min(len(s), rnd.choice([1, 2]))):
            if not ({x, *syms} >= {"SYM-ZONE-HOT", "SYM-ZONE-COLD"}):
                syms.append(x)
        sop = sop_in_force(fm, inc["ts"].strftime(FMT), versions)
        triage = sop_in_force(None, inc["ts"].strftime(FMT), [v for v in versions if v["family"] == "SOP-110"])
        steps = (sop if inc["disclosure"] != "unknown" else triage)["steps"]
        deviation = None
        shown = list(range(len(steps)))
        if inc["disclosure"] != "unknown" and rnd.random() < 0.3:
            deviation = rnd.choice([i for i in range(1, len(steps) - 1)])
            shown.remove(deviation)
        wo = by_resolves.get(inc["id"])
        mention_wo = bool(wo) and rnd.random() < 0.5
        header_equipment = rnd.random() < 0.6
        brief = {"ref": ref, "time": inc["ts"].strftime("%H:%M"), "zone": zone["long_name"], "space": space["name"],
                 "symptoms": [rnd.choice(SYMPTOMS[x]).format(space=space["name"]) for x in syms],
                 "disclosure": inc["disclosure"], "cause": rnd.choice(STATED[fm]).format(sev=sev),
                 "implied": IMPLIED[fm].format(sev=sev), "actions": [steps[i] for i in shown]}
        narrative = narrative_llm(brief, inc, rnd) if use_llm else narrative_template(brief, rnd)
        lines = [f"# Incident Report {inc['report_no']}", "",
                 f"**Report No.:** {inc['report_no']}",
                 f"**Date/Time:** {inc['ts'].strftime(FMT)}",
                 f"**Location:** {rnd.choice([zone['long_name'], zone['name'], space['name'] + ', ' + zone['name'], 'Level ' + zone['id'][6] + ' - ' + zone['orientation'] + ' side'])}",
                 f"**Reported by:** {rnd.choice(REPORTERS)} ({rnd.choice(['Facilities Day Shift', 'Facilities Night Shift', 'BMS Operator', 'Terminal Ops'])})",
                 f"**Severity:** {inc['severity']}"]
        if header_equipment:
            lines.append(f"**Equipment:** {asset_refs(ahu, zones, rnd)[1] if style != 'ambiguous' else ref}")
        lines += ["", "## Narrative", narrative["narrative"], "", "## Actions Taken"]
        lines += [f"- {a}" for a in narrative["actions"]]
        lines += ["", "## Root Cause"]
        if inc["disclosure"] == "stated":
            lines.append(narrative["cause_sentence"])
        elif inc["disclosure"] == "implied":
            lines.append(rnd.choice(["See narrative.", "Pending vendor report; see observations above.", "To be confirmed by vendor."]))
        else:
            lines.append(rnd.choice(UNKNOWN_CAUSE))
        lines += ["", "## Follow-up"]
        if mention_wo:
            lines.append(f"Corrective work order {wo['id']} raised ({vendors[wo['assigned_to']]}).")
        elif wo:
            lines.append(rnd.choice(["CM raised in CMMS.", "Vendor attending; WO in CMMS.", "Work order raised."]))
        else:
            lines.append(rnd.choice(["None required.", "Monitor.", "No WO raised."]))
        md = "\n".join(lines) + "\n"
        path = GEN / "incidents" / f"{inc['report_no']}.{'pdf' if inc['id'] in pdf_ids else 'md'}"
        if inc["id"] in pdf_ids:
            render_pdf(md, path)
        else:
            path.write_text(md)
        gt_inc.append({"id": inc["id"], "doc_id": inc["doc_id"], "report_no": inc["report_no"], "path": str(path.relative_to(ROOT)),
                       "ts": inc["ts"].strftime(FMT), "asset": inc["asset"], "asset_ref_style": style, "asset_ref": ref,
                       "zone": zone["id"], "root_cause": fm, "cause_disclosure": inc["disclosure"], "symptoms": syms,
                       "severity": inc["severity"], "resolving_wo": wo["id"] if wo else None, "wo_mentioned_in_text": mention_wo,
                       "sop_in_force": sop["id"] if sop else None,
                       "sop_compliance": "unknown" if inc["disclosure"] == "unknown" else ("deviation" if deviation is not None else "followed"),
                       "skipped_step": (deviation + 1) if deviation is not None else None,
                       "alarms_before": [a["id"] for a in alarms if a["for_incident"] == inc["id"]],
                       "pdf": inc["id"] in pdf_ids})

    for v in versions:
        (GEN / "sops" / f"{v['id']}.md").write_text(sop_markdown(v))

    # ---- CSVs
    with open(GEN / "work_orders.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["wo_id", "asset_id", "wo_type", "opened", "closed", "assigned_to", "assigned_name", "priority", "status", "text"])
        for o in wos:
            w.writerow([o["id"], o["asset_id"], o["wo_type"], o["opened"].strftime(FMT), o["closed"].strftime(FMT) if o["closed"] else "",
                        o["assigned_to"], vendors[o["assigned_to"]], o["priority"], "CLOSED" if o["closed"] else "OPEN", o["text"]])
    with open(GEN / "alarms.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["alarm_id", "ts", "point_id", "kind", "priority"])
        for a in alarms:
            w.writerow([a["id"], a["ts"].strftime(FMT), a["point_id"], a["kind"], a["priority"]])
    (GEN / "vendors.csv").write_text("id,name,kind,speciality\n" + "".join(f"{v['id']},{v['name']},vendor,\"{v['speciality']}\"\n" for v in site["vendors"])
                                     + "".join(f"{t['id']},{t['name']},team,\n" for t in site["teams"]))

    # ---- ground truth
    links = []
    for g in gt_inc:
        links.append({"type": "AFFECTED", "src": g["id"], "dst": g["asset"]})
        links.append({"type": "ROOT_CAUSE", "src": g["id"], "dst": g["root_cause"], "disclosure": g["cause_disclosure"]})
        if g["resolving_wo"]:
            links.append({"type": "RESOLVED_BY", "src": g["id"], "dst": g["resolving_wo"]})
        if g["sop_in_force"]:
            links.append({"type": "SHOULD_FOLLOW", "src": g["id"], "dst": g["sop_in_force"]})
        for s in g["symptoms"]:
            links.append({"type": "HAS_SYMPTOM", "src": g["id"], "dst": s})
    for o in wos:
        links.append({"type": "PERFORMED_ON", "src": o["id"], "dst": o["asset_id"]})
    GT.mkdir(parents=True, exist_ok=True)
    (GT / "links.json").write_text(json.dumps({
        "seed": seed, "generator": "llm" if use_llm else "template",
        "incidents": gt_inc,
        "work_orders": [{"id": o["id"], "asset": o["asset_id"], "type": o["wo_type"], "opened": o["opened"].strftime(FMT),
                         "assigned_to": o["assigned_to"], "resolves": o.get("resolves"), "planted_before": o.get("planted_for")} for o in wos],
        "sops": [{k: v[k] for k in ("id", "family", "version", "fm", "title", "effective_from", "effective_to", "supersedes")} | {"n_steps": len(v["steps"])} for v in versions],
        "symptoms": SYMPTOM_NAMES,
        "alarm_signatures": {k: {"component_role": r, "point_class": c, "kind": kd} for k, (r, c, kd) in SIGNATURE.items()},
        "links": links,
    }, indent=1))
    return gt_inc, wos, alarms, versions


def narrative_template(b: dict, rnd) -> dict:
    ref = b["ref"]
    opener = rnd.choice(OPENERS).format(time=b["time"], ref=ref, Ref=ref[0].upper() + ref[1:])
    sym = b["symptoms"]
    body = f"{opener} {sym[0][0].upper() + sym[0][1:]}"
    body += (f", and {sym[1]}." if len(sym) > 1 else ".")
    if len(sym) > 2:
        body += f" It was also noted that {sym[2]}."
    if b["disclosure"] == "implied":
        body += " " + b["implied"]
    elif b["disclosure"] == "stated":
        body += " " + rnd.choice(["Tech attended and checked the unit.", "Vendor was called out.", "Shift engineer investigated on site."])
    else:
        body += " " + rnd.choice(["Unit was checked over but nothing obvious was found.", "Issue cleared before the vendor arrived."])
    return {"narrative": body, "actions": b["actions"], "cause_sentence": rnd.choice(STATED_FRAMES).format(c=b["cause"])}


def narrative_llm(b: dict, inc: dict, rnd) -> dict:
    from kg import llm
    prompt, ver = llm.load_prompt("generate_incident.md")
    out = llm.structured("generate", f"{inc['id']}|{ver}|{json.dumps(b, sort_keys=True)}", prompt, json.dumps(b, indent=1),
                         "incident_text", {"type": "object", "required": ["narrative", "actions", "cause_sentence"], "properties": {
                             "narrative": {"type": "string"}, "actions": {"type": "array", "items": {"type": "string"}},
                             "cause_sentence": {"type": "string"}}})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--llm", action="store_true", help="have Claude write narratives (needs ANTHROPIC_API_KEY)")
    a = ap.parse_args()
    if a.llm:
        from kg import config
        if not config.llm_enabled():
            sys.exit("--llm needs ANTHROPIC_API_KEY")
    inc, wos, alarms, versions = build(a.seed, a.llm)
    from collections import Counter
    print(f"incidents: {len(inc)} ({sum(i['pdf'] for i in inc)} PDF) disclosure={dict(Counter(i['cause_disclosure'] for i in inc))}")
    print(f"  asset reference styles: {dict(Counter(i['asset_ref_style'] for i in inc))}")
    print(f"work orders: {len(wos)} {dict(Counter(w['wo_type'] for w in wos))}")
    print(f"alarms: {len(alarms)} ({sum(1 for x in alarms if x['for_incident'])} incident-related)")
    print(f"SOP documents: {len(versions)} ({sum(1 for v in versions if v['version'] == 2)} v2)")
    print("wrote data/generated/{incidents,sops,work_orders.csv,alarms.csv,vendors.csv} and data/ground_truth/links.json")


if __name__ == "__main__":
    main()
