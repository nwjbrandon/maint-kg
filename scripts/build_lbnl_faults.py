"""Record the LBNL AHU fault list per dataset in data/processed/lbnl_faults.json.

The inventory PDFs lay the fault tables out in multi-line cells that pypdf extracts
out of order, so the table below was transcribed from the PDFs by hand (see
PROGRESS.md). This script re-reads the PDFs and verifies that every entry's
`evidence` phrase actually occurs in the source text, so the list can't drift
from the documents.

    uv run python scripts/build_lbnl_faults.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "lbnl"
OUT = ROOT / "data" / "processed" / "lbnl_faults.json"

# Canonical failure modes used across the site (FailureMode nodes are seeded from these).
FAILURE_MODES = {
    "FM-OAT-BIAS": {"name": "Outdoor air temperature sensor bias", "component_class": "Outside_Air_Temperature_Sensor",
                    "component": "OA temperature sensor"},
    "FM-SAT-BIAS": {"name": "Supply air temperature sensor bias", "component_class": "Supply_Air_Temperature_Sensor",
                    "component": "SA temperature sensor"},
    "FM-OAD-STUCK": {"name": "Outdoor air damper stuck", "component_class": "Outside_Damper", "component": "OA damper"},
    "FM-CCV-LEAK": {"name": "Cooling coil valve leaking", "component_class": "Chilled_Water_Coil", "component": "cooling coil valve"},
    "FM-CCV-STUCK": {"name": "Cooling coil valve stuck", "component_class": "Chilled_Water_Coil", "component": "cooling coil valve"},
    "FM-HCV-LEAK": {"name": "Heating coil valve leaking", "component_class": "Hot_Water_Coil", "component": "heating coil valve"},
    "FM-HCV-STUCK": {"name": "Heating coil valve stuck", "component_class": "Hot_Water_Coil", "component": "heating coil valve"},
}

DATASETS = [
    {
        "dataset": "SDAHU", "title": "Simulated single-duct VAV AHU", "pdf": "SDAHU_inventory.pdf",
        "brick_model": "SDAHU_ttl/LBNL_FDD_Data_Sets_SDAHU_ttl.ttl",
        "notes": "Each faulted case lasts one simulated year (TMY Chicago); no calendar dates.",
        "faults": [
            {"fm": "FM-OAT-BIAS", "fault": "Outdoor air temperature sensor bias", "severities": ["+2°C", "+4°C", "-2°C", "-4°C"], "dates": None, "evidence": "Outdoor air temperature sensor"},
            {"fm": "FM-SAT-BIAS", "fault": "Supply air temperature sensor bias", "severities": ["+2°C", "+4°C", "-2°C", "-4°C"], "dates": None, "evidence": "Supply air temperature sensor"},
            {"fm": "FM-OAD-STUCK", "fault": "OA damper stuck", "severities": ["10% (minimum)", "25% open", "75% open", "100% open"], "dates": None, "evidence": "OA Damper Stuck"},
            {"fm": "FM-CCV-LEAK", "fault": "Cooling coil valve leaking", "severities": ["10%", "25%", "40%", "50%"], "dates": None, "evidence": "Cooling coil valve leaking"},
            {"fm": "FM-CCV-STUCK", "fault": "Cooling coil valve stuck", "severities": ["10%", "25%", "50%", "75%"], "dates": None, "evidence": "Cooling coil valve stuck"},
        ],
    },
    {
        "dataset": "MZVAV-1", "title": "Simulated multi-zone VAV AHU (Chicago)", "pdf": "LBNLDataSynthesisInventory.pdf",
        "brick_model": None, "notes": "Faults last one day; listed as weekly date ranges in 2017.",
        "faults": [
            {"fm": "FM-OAT-BIAS", "fault": "Outdoor air temperature sensor bias", "severities": ["+1°C", "+2°C", "+4°C", "-1°C", "-2°C", "-4°C"],
             "dates": ["2017-02-06/2017-02-12", "2017-02-13/2017-02-19", "2017-02-20/2017-02-26", "2017-02-27/2017-03-05", "2017-03-06/2017-03-12", "2017-03-13/2017-03-19"],
             "evidence": "Outdoor air temperature sensor bias"},
        ],
    },
    {
        "dataset": "MZVAV-2", "title": "Multi-zone VAV AHU, Iowa (experimental 2-1 + simulated 2-2)", "pdf": "LBNLDataSynthesisInventory.pdf",
        "brick_model": None, "notes": "ASHRAE RP-1312 data; one fault per day.",
        "faults": [
            {"fm": "FM-HCV-LEAK", "fault": "Heating coil valve leaking", "severities": ["Stage 1: 0.4 GPM", "Stage 2: 1.0 GPM", "Stage 3: 2.0 GPM"], "dates": ["2007-08-28", "2007-08-29", "2007-08-30"], "evidence": "Manually open heating coil"},
            {"fm": "FM-OAD-STUCK", "fault": "OA damper stuck", "severities": ["fully closed", "40% open", "45% open", "55% open"], "dates": ["2008-02-12", "2008-05-07", "2008-05-08", "2007-09-05", "2007-09-06"], "evidence": "indicate that OA damper is"},
            {"fm": "FM-CCV-STUCK", "fault": "Cooling coil valve stuck", "severities": ["fully closed", "fully open", "15% open", "65% open"], "dates": ["2008-05-06", "2007-08-31", "2008-05-15", "2007-09-01", "2007-09-02"], "evidence": "Valve of Cooling Coil"},
        ],
    },
    {
        "dataset": "SZVAV", "title": "Experimental single-zone VAV AHU (summer 2017)", "pdf": "LBNLDataSynthesisInventory.pdf",
        "brick_model": None, "notes": "Faults imposed at 00:00 and lasted one day.",
        "faults": [
            {"fm": "FM-OAD-STUCK", "fault": "OA damper stuck", "severities": ["minimum position", "fully open (100%)"], "dates": ["2017-09-18", "2017-09-19"], "evidence": "OA Damper Stuck"},
            {"fm": "FM-HCV-STUCK", "fault": "Heating coil valve stuck", "severities": ["fully open (100%)", "partially open (50%)"], "dates": ["2017-09-14", "2017-09-15"], "evidence": "Valve of Heating Coil Stuck"},
            {"fm": "FM-HCV-LEAK", "fault": "Heating coil valve leaking", "severities": ["40% of max coil valve flow"], "dates": ["2017-09-12"], "evidence": "40% of max coil"},
            {"fm": "FM-CCV-STUCK", "fault": "Cooling coil valve stuck", "severities": ["fully open (100%)"], "dates": ["2017-09-22"], "evidence": "Valve of Cooling Coil Stuck"},
            {"fm": "FM-CCV-LEAK", "fault": "Cooling coil valve leaking", "severities": ["50% of max coil valve flow"], "dates": ["2017-09-11"], "evidence": "50% of max coil"},
        ],
    },
    {
        "dataset": "DDAHU", "title": "Simulated dual-duct AHU", "pdf": None,
        "brick_model": "DDAHU_ttl/LBNL_FDD_Data_Sets_DDAHU_ttl.ttl",
        "notes": "Inventory PDF link on the LBNL dataset page returns HTTP 404; fault list not recorded. Brick model only.",
        "faults": [],
    },
]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def main() -> int:
    texts: dict[str, str] = {}
    for d in DATASETS:
        if d["pdf"] and d["pdf"] not in texts:
            p = RAW / d["pdf"]
            if not p.exists():
                print(f"missing {p}; run scripts/download_data.py first")
                return 1
            texts[d["pdf"]] = norm(" ".join(pg.extract_text() or "" for pg in PdfReader(p).pages))
    problems = []
    for d in DATASETS:
        for f in d["faults"]:
            f.update({k: v for k, v in FAILURE_MODES[f["fm"]].items() if k != "name"})
            ok = norm(f["evidence"]) in texts[d["pdf"]]
            f["verified_in_pdf"] = ok
            if not ok:
                problems.append(f"{d['dataset']}: '{f['evidence']}' not found in {d['pdf']}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"failure_modes": FAILURE_MODES, "datasets": DATASETS}, indent=2, ensure_ascii=False))
    n = sum(len(d["faults"]) for d in DATASETS)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(DATASETS)} datasets, {n} fault entries, {len(FAILURE_MODES)} failure modes")
    for p in problems:
        print("  UNVERIFIED:", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
