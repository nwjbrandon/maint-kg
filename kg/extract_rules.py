"""Deterministic rule-based extractor: the offline fallback for kg.extract (no LLM configured).

Keyword lexicons + regex. Produces the same output shape as the LLM extractor. It is weaker on
paraphrased text: an LLM run is the reference configuration.
"""
from __future__ import annotations

import re

from . import vocab

VERSION = "rules@1"

ASSET_RE = re.compile(
    r"(?:\b(?:AHU|A\.H\.U\.|AH)[\s\-#]*(?:no\.\s*)?0?\d\b"
    r"|\bair[\s-]handl(?:er|ing unit)\s*(?:#|no\.\s*)?\s*0?\d\b"
    r"|\bunit\s+0?\d\b"
    r"|\bthe\s+(?:air handler|AHU)\s+(?:serving|feeding|on|that serves)\s+[^.,;]{3,40}"
    r"|\bthe\s+L\d\s+(?:\w+\s+)?(?:AHU|air handler)\b"
    r"|\bone of the level \d air handlers\b)", re.I)
FM_LEXICON = {
    "FM-OAT-BIAS": [r"out(?:door|side) air (?:temp(?:erature)?|temp) sensor", r"\boat sensor", r"oa temp(?:erature)? sensor"],
    "FM-SAT-BIAS": [r"supply air temp(?:erature)? sensor", r"\bsat sensor", r"discharge air (?:temp(?:erature)? )?sensor"],
    "FM-OAD-STUCK": [r"(?:outdoor|outside|oa) (?:air )?damper", r"\boad\b"],
    "FM-CCV-LEAK": [r"(?:chilled water|chw|cooling coil) valve.{0,40}(?:pass|leak|let(?:ting)? by|not seating)",
                    r"(?:pass|leak).{0,30}(?:chilled water|chw|cooling coil) valve"],
    "FM-CCV-STUCK": [r"(?:chilled water|chw|cooling coil) valve.{0,40}(?:stuck|seized|jammed)",
                     r"(?:stuck|seized|jammed).{0,30}(?:chilled water|chw|cooling coil) valve"],
    "FM-HCV-LEAK": [r"(?:hot water|hw|heating coil|heating) valve.{0,40}(?:pass|leak|let(?:ting)? by)",
                    r"(?:pass|leak).{0,30}(?:hot water|hw|heating coil|heating) valve"],
    "FM-HCV-STUCK": [r"(?:hot water|hw|heating coil|heating) valve.{0,40}(?:stuck|seized|jammed)",
                     r"(?:stuck|seized|jammed).{0,30}(?:hot water|hw|heating coil|heating) valve"],
}
SENSOR_FAULT = r"(?:bias|drift|out of cal|faulty|reading off|off by)"
SYM_LEXICON = {
    "SYM-ZONE-HOT": [r"too warm", r"hot complaint", r"78-79", r"\bwarm\b"],
    "SYM-ZONE-COLD": [r"\bcold\b(?! water)", r"chilly", r"66°F"],
    "SYM-SAT-HIGH": [r"(?:supply air temp|SAT).{0,40}(?:high|above setpoint)"],
    "SYM-SAT-LOW": [r"(?:supply air temp|SAT).{0,40}(?:below setpoint|low)"],
    "SYM-HUMID": [r"humid", r"\bRH\b"],
    "SYM-ENERGY": [r"energy", r"consumption", r"\bmeter\b"],
    "SYM-ECON": [r"economi[sz]er", r"mixed air temp"],
    "SYM-SIMUL": [r"simultaneous heating and cooling", r"heating and cooling (?:were )?both"],
    "SYM-SENSOR": [r"handheld", r"spot check", r"disagreed", r"did not match"],
    "SYM-CO2": [r"CO2", r"stale", r"fresh air"],
}
UNKNOWN_RE = re.compile(r"not determined|under investigation|unknown|no fault found|nothing obvious", re.I)


def _sentences(text: str):
    for m in re.finditer(r"[^.\n]+[.\n]?", text):
        yield m.group(0).strip()


def classify_fault(text: str) -> str | None:
    t = text.lower()
    for fm, pats in FM_LEXICON.items():
        for p in pats:
            if re.search(p, t):
                if fm in ("FM-OAT-BIAS", "FM-SAT-BIAS") and not re.search(SENSOR_FAULT, t):
                    continue
                if fm == "FM-OAD-STUCK" and not re.search(r"stuck|seized|jammed|did not move|not move", t):
                    continue
                return fm
    return None


def incident(chunks: list[dict]) -> dict:
    from .extract import strip_header
    out = {"title": "", "summary": "", "asset_mentions": [], "symptoms": [], "wo_references": [], "actions": [],
           "root_cause": {"status": "unknown", "failure_mode_id": "UNKNOWN", "text": "", "chunk_id": chunks[0]["id"], "confidence": 0.5}}
    seen_sym = set()
    for c in chunks:
        body = strip_header(c["text"])
        for m in ASSET_RE.finditer(body):
            out["asset_mentions"].append({"text": m.group(0).strip(), "chunk_id": c["id"], "role": "affected", "confidence": 0.8})
        for sid, pats in SYM_LEXICON.items():
            for p in pats:
                m = re.search(p, body, re.I)
                if m and sid not in seen_sym:
                    seen_sym.add(sid)
                    out["symptoms"].append({"symptom_id": sid, "text": m.group(0), "chunk_id": c["id"], "confidence": 0.7})
                    break
        for m in re.finditer(r"\bWO-\d{5}\b", body):
            out["wo_references"].append({"wo_id": m.group(0), "text": m.group(0), "chunk_id": c["id"]})
        for m in re.finditer(r"^- (.+)$", body, re.M):
            if "Actions" in c["section"]:
                out["actions"].append({"text": m.group(1), "chunk_id": c["id"]})
        rc = re.search(r"## Root Cause\s*\n(.+)", c["text"])
        if rc:
            line = rc.group(1).strip()
            fm = classify_fault(line)
            if fm and not UNKNOWN_RE.search(line):
                out["root_cause"] = {"status": "stated", "failure_mode_id": fm, "text": line, "chunk_id": c["id"], "confidence": 0.85}
            elif not UNKNOWN_RE.search(line):
                for s in _sentences(body):
                    fm = classify_fault(s)
                    if fm:
                        out["root_cause"] = {"status": "implied", "failure_mode_id": fm, "text": s, "chunk_id": c["id"], "confidence": 0.5}
                        break
    first = next((s for s in _sentences(strip_header(chunks[0]["text"])) if len(s) > 20), "")
    out["summary"], out["title"] = first, (out["symptoms"][0]["symptom_id"].replace("SYM-", "").replace("-", " ").title() if out["symptoms"] else "AHU incident")
    return out


def sop(hdr: dict) -> dict:
    text = hdr.get("Applies to fault", "")
    names = {v["name"].lower(): k for k, v in vocab.failure_modes().items()}
    fm = names.get(text.lower().split(" (")[0].strip())
    return {"failure_mode_id": fm or "NONE", "confidence": 0.95 if fm else 0.9, "evidence": text,
            "applicable_equipment": hdr.get("Applicable equipment", "")}


WO_ACTIONS = {"replace": r"rplc|replac|chg|change", "repair": r"rebuild|repair|fix", "inspect": r"insp|chk|check",
              "clean": r"cln|clean|wash", "calibrate": r"\bcal\b|calib|offset", "adjust": r"adj", "lubricate": r"lube|grease",
              "test": r"test|stroke", "reset": r"reset", "investigate": r"investigat|attend|nff"}
WO_COMPONENT = [("filter", r"filt|flt"), ("cooling coil valve", r"ccv|chw valve|cc valve"), ("heating coil valve", r"hcv|hw valve|htg"),
                ("OA damper", r"oa dmpr|oad|dmpr|damper"), ("supply air temperature sensor", r"sat|disch air"),
                ("outdoor air temperature sensor", r"oat|oa temp"), ("cooling coil", r"\bcc\b|coil"), ("belt", r"belt"), ("VFD", r"vfd")]
WO_FM = [("FM-CCV-LEAK", r"(ccv|chw valve|cc valve).*(pass|leak|seat)"), ("FM-CCV-STUCK", r"(ccv|chw valve|cc valve).*(stuck|seiz)"),
         ("FM-HCV-LEAK", r"(hcv|hw valve|htg).*(pass|leak|letting)"), ("FM-HCV-STUCK", r"(hcv|hw valve|htg).*(stuck|jam|fail)"),
         ("FM-OAD-STUCK", r"(oa dmpr|oad).*(stuck|seiz|fail)"), ("FM-SAT-BIAS", r"(sat|disch air).*(drift|rplc|offset)"),
         ("FM-OAT-BIAS", r"(oat|oa temp).*(off|faulty|adj offset)")]


def work_order(w: dict) -> dict:
    t = w["text"].lower()
    fm = next((f for f, p in WO_FM if re.search(p, t)), "NONE") if w["type"] == "CM" else "NONE"
    return {"wo_id": w["id"], "actions": [a for a, p in WO_ACTIONS.items() if re.search(p, t)],
            "component": next((c for c, p in WO_COMPONENT if re.search(p, t)), ""),
            "symptom_ids": [], "failure_mode_hint": fm, "confidence": 0.7 if fm != "NONE" else 0.9}
