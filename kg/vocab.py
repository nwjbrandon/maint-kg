"""Controlled vocabularies the pipeline normalises to.

FailureModes are seeded from the LBNL fault list (data/processed/lbnl_faults.json).
Symptoms are a small hand-written taxonomy of AHU symptoms. This is domain knowledge,
not ground truth: no incident-to-symptom links live here.
"""
from __future__ import annotations

import json

from . import config

SYMPTOMS = {
    "SYM-ZONE-HOT": ("Zone too warm", ["too warm", "hot complaint", "zone temp high", "overheating", "stuffy and warm"]),
    "SYM-ZONE-COLD": ("Zone too cold", ["too cold", "cold complaint", "zone temp low", "felt cold", "chilly"]),
    "SYM-SAT-HIGH": ("Supply air temperature high", ["supply air temp high", "sat above setpoint", "discharge air warm"]),
    "SYM-SAT-LOW": ("Supply air temperature low", ["supply air temp low", "sat below setpoint", "discharge air cold"]),
    "SYM-HUMID": ("High humidity", ["humid", "high rh", "muggy", "condensation"]),
    "SYM-ENERGY": ("Abnormal energy/water use", ["energy use high", "abnormal consumption", "chilled water use", "hot water use", "meter"]),
    "SYM-ECON": ("Economiser malfunction", ["economiser", "economizer", "mixed air temp wrong", "free cooling not working"]),
    "SYM-SIMUL": ("Simultaneous heating and cooling", ["simultaneous heating and cooling", "heating and cooling both active"]),
    "SYM-SENSOR": ("Sensor reading mismatch", ["sensor mismatch", "reading disagreed", "spot check", "handheld", "sensor drift"]),
    "SYM-CO2": ("High CO2 / low ventilation", ["co2 high", "stale air", "low fresh air", "poor ventilation"]),
}

# Alarm signature per failure mode: the component (Brick class) whose point raises the alarm, and the alarm kind.
# Used by the inferred-ROOT_CAUSE rule in link.py. Domain knowledge (how each LBNL fault shows up in a BMS).
ALARM_SIGNATURES = {
    "FM-OAT-BIAS": ("Outside_Air_Temperature_Sensor", "SENSOR_DEVIATION"),
    "FM-SAT-BIAS": ("Supply_Air_Temperature_Sensor", "SENSOR_DEVIATION"),
    "FM-OAD-STUCK": ("Outside_Damper", "CMD_FEEDBACK_MISMATCH"),
    "FM-CCV-LEAK": ("Chilled_Water_Coil", "VALVE_LEAK_SUSPECT"),
    "FM-CCV-STUCK": ("Chilled_Water_Coil", "CMD_FEEDBACK_MISMATCH"),
    "FM-HCV-LEAK": ("Hot_Water_Coil", "VALVE_LEAK_SUSPECT"),
    "FM-HCV-STUCK": ("Hot_Water_Coil", "CMD_FEEDBACK_MISMATCH"),
}


def failure_modes() -> dict[str, dict]:
    data = json.loads((config.PROCESSED / "lbnl_faults.json").read_text())
    out = {}
    for fid, fm in data["failure_modes"].items():
        sources = [d["dataset"] for d in data["datasets"] if any(f["fm"] == fid for f in d["faults"])]
        out[fid] = {"id": fid, "name": fm["name"], "component_class": fm["component_class"],
                    "component": fm["component"], "lbnl_datasets": sources}
    return out
