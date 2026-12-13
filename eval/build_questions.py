"""Build eval/questions.yaml from the ground truth (links.json, work_orders.csv, site.json).

Expected facts are computed, not hand-written, so they stay correct if the data is regenerated.
Aggregations over rule-defined relations (PRECEDED) apply the same rule to ground-truth links.

    uv run python eval/build_questions.py
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GT = json.loads((ROOT / "data/ground_truth/links.json").read_text())
SITE = json.loads((ROOT / "data/generated/site.json").read_text())
WOS = list(csv.DictReader(open(ROOT / "data/generated/work_orders.csv")))
FM = json.loads((ROOT / "data/processed/lbnl_faults.json").read_text())["failure_modes"]
EQ = {e["id"]: e for e in SITE["equipment"]}
INC = sorted(GT["incidents"], key=lambda i: i["ts"])
SOPS = {s["id"]: s for s in GT["sops"]}
T = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M")  # noqa: E731
VENDORS = {v["id"]: v["name"] for v in SITE["vendors"]} | {t["id"]: t["name"] for t in SITE["teams"]}


def parts(ahu):
    return {ahu} | {e for e, x in EQ.items() if x["parent"] == ahu}


def upstream(ids):
    return {e for e, x in EQ.items() if set(x["feeds"]) & ids}


def wos_before(ahu, ts, days, include_upstream=True):
    scope = parts(ahu) | (upstream(parts(ahu)) if include_upstream else set())
    return [w for w in WOS if w["asset_id"] in scope and T(ts) - timedelta(days=days) <= T(w["opened"]) < T(ts)]


def sop_steps(sop_id):
    fam, v = sop_id.rsplit("-v", 1)
    text = (ROOT / f"data/generated/sops/{sop_id}.md").read_text()
    return [l.split(". ", 1)[1] for l in text.splitlines() if l[:2].rstrip(".").isdigit() and ". " in l]


def doc(i):
    return i["doc_id"]


Q = []


def add(cat, q, expected, facts, docs=()):
    Q.append({"id": len(Q) + 1, "category": cat, "question": q, "expected": expected, "facts": facts, "expected_docs": list(docs)})


# ---------------------------------------------------------------- single-hop
z = "ZONE-L2-E"
vavs = [e for e, x in EQ.items() if z in x["feeds"]]
ahu = next(e for e, x in EQ.items() if set(vavs) & set(x["feeds"]))
add("single-hop", "What feeds Zone L2 East?", f"{ahu} via {', '.join(vavs)}", [f"{ahu} feeds the zone through VAV boxes {', '.join(vavs)}"])
desc = next(i for i in INC if i["asset_ref_style"] == "descriptive" and i["cause_disclosure"] == "stated")
add("single-hop", f"Which air handler was affected in incident report {desc['report_no']}?", desc["asset"],
    [f"The affected equipment is {desc['asset']}"], [doc(desc)])
res = next(i for i in INC if i["resolving_wo"] and i["cause_disclosure"] == "stated" and i["wo_mentioned_in_text"])
wo = next(w for w in WOS if w["wo_id"] == res["resolving_wo"])
add("single-hop", f"Who performed work order {wo['wo_id']} and what was done?", f"{wo['assigned_name']}: {wo['text']}",
    [f"{wo['wo_id']} was performed by {wo['assigned_name']}", f"work text: {wo['text']}"], [wo["wo_id"]])
st = [i for i in INC if i["cause_disclosure"] == "stated"][5]
add("single-hop", f"What was the root cause of {st['id']}?", FM[st["root_cause"]]["name"],
    [f"Root cause: {FM[st['root_cause']]['name']}", "the cause is stated in the report"], [doc(st)])
add("single-hop", "Which zones does AHU-05 serve?", ", ".join(EQ["AHU-05"]["serves_zones"]),
    [f"AHU-05 serves {', '.join(EQ['AHU-05']['serves_zones'])} (Level 3 North and Level 3 East)"])
s2 = INC[30]
add("single-hop", f"What was the severity of incident {s2['report_no']} and when did it happen?", f"{s2['severity']}, {s2['ts']}",
    [f"Severity {s2['severity']}", f"Date/time {s2['ts']}"], [doc(s2)])

# ---------------------------------------------------------------- temporal
for a, days in (("AHU-03", 14), ("AHU-01", 30)):
    last = [i for i in INC if i["asset"] == a][-1]
    ws = wos_before(a, last["ts"], days, include_upstream=False)
    add("temporal", f"What maintenance happened on {a.replace('-0', '-')} in the {days} days before its last incident?",
        f"Last incident {last['id']} at {last['ts']}; work orders: " + (", ".join(f"{w['wo_id']} ({w['wo_type']}, {w['opened']})" for w in ws) or "none"),
        [f"The last incident on {a} is {last['id']} at {last['ts']}"] + [f"{w['wo_id']} {w['wo_type']} opened {w['opened']}: {w['text']}" for w in ws]
        + ([] if ws else ["no work orders in that window"]), [doc(last)])
last5 = [i for i in INC if i["asset"] == "AHU-05"][-1]
add("temporal", "When was the last incident on AHU-05 and what caused it?", f"{last5['id']} at {last5['ts']}; cause {last5['root_cause']} ({last5['cause_disclosure']})",
    [f"{last5['id']} at {last5['ts']}", f"cause: {FM[last5['root_cause']]['name']}" if last5["cause_disclosure"] != "unknown" else "cause not determined/unknown",
     "if the cause is not stated in the report it must be presented as inferred or unknown" if last5["cause_disclosure"] != "stated" else "cause stated in the report"], [doc(last5)])
n25 = sum(1 for i in INC if i["asset"] == "AHU-03" and i["ts"].startswith("2025"))
add("temporal", "How many incidents did AHU-03 have in 2025?", str(n25), [f"{n25} incidents on AHU-03 in 2025"])
rv = [i for i in INC if i["resolving_wo"] and not i["wo_mentioned_in_text"]][3]
rw = next(w for w in WOS if w["wo_id"] == rv["resolving_wo"])
add("temporal", f"Which work order resolved {rv['id']}, and when was it closed?", f"{rw['wo_id']}, closed {rw['closed'] or 'still open'}",
    [f"{rw['wo_id']} resolved it", f"closed {rw['closed'] or 'not closed'}"], [rw["wo_id"]])
mar = [i for i in INC if i["ts"].startswith("2026-03")]
add("temporal", "Which incidents happened in March 2026?", ", ".join(i["id"] for i in mar) or "none",
    [f"{i['id']} on {i['ts'][:10]} ({i['asset']})" for i in mar] or ["no incidents in March 2026"])
add("temporal", "Which version of SOP-103 was in force on 2025-12-01?", "SOP-103 version 2 (effective 2025-10-01)",
    ["SOP-103 version 2", "effective from 2025-10-01, superseding version 1"], ["DOC-SOP-103-v2"])

# ---------------------------------------------------------------- multi-hop
s102 = sop_steps("SOP-102-v1")
add("multi-hop", "Which SOP applies to a supply-air temperature sensor fault, and what does its step 3 say?", f"SOP-102 v1; step 3: {s102[2]}",
    ["SOP-102 (version 1)", f"step 3: {s102[2]}"], ["DOC-SOP-102-v1"])
cc = next(i for i in INC if i["root_cause"] == "FM-CCV-STUCK" and i["sop_in_force"] == "SOP-105-v2" and i["cause_disclosure"] == "stated")
st5 = sop_steps("SOP-105-v2")
add("multi-hop", f"For incident {cc['report_no']}, which SOP version should have been followed, and what does its step 4 say?",
    f"SOP-105 v2; step 4: {st5[3]}", ["SOP-105 version 2 (in force at the incident time)", f"step 4: {st5[3]}"], [doc(cc), "DOC-SOP-105-v2"])
dev = next(i for i in INC if i["sop_compliance"] == "deviation" and i["cause_disclosure"] == "stated")
dsteps = sop_steps(dev["sop_in_force"])
add("multi-hop", f"Was the SOP followed for {dev['id']}?", f"No: step {dev['skipped_step']} of {dev['sop_in_force']} has no matching action",
    [f"SOP in force: {dev['sop_in_force']}", f"not fully followed: step {dev['skipped_step']} ({dsteps[dev['skipped_step'] - 1]}) has no matching recorded action"], [doc(dev)])
fol = next(i for i in INC if i["sop_compliance"] == "followed" and i["cause_disclosure"] == "stated" and i["id"] > dev["id"])
add("multi-hop", f"Was the SOP followed for {fol['id']}?", f"Yes, all steps of {fol['sop_in_force']} have a matching action",
    [f"SOP in force: {fol['sop_in_force']}", "all steps have a matching recorded action (followed)"], [doc(fol)])
l2 = [i for i in INC if i["asset"] == "AHU-02" and i["resolving_wo"]][-1]
l2w = next(w for w in WOS if w["wo_id"] == l2["resolving_wo"])
add("multi-hop", "Which vendor or team performed the work order that resolved the most recent resolved incident on AHU-02?",
    f"{l2w['assigned_name']} ({l2w['wo_id']} for {l2['id']})", [f"incident {l2['id']}", f"resolved by {l2w['wo_id']}", f"performed by {l2w['assigned_name']}"], [l2w["wo_id"]])
sy = [i for i in INC if i["cause_disclosure"] == "stated"][10]
add("multi-hop", f"What symptoms were reported in {sy['id']}, and what failure mode caused them?",
    f"symptoms {sy['symptoms']}; cause {sy['root_cause']}",
    [f"symptoms include {', '.join(GT['symptoms'][s] for s in sy['symptoms'])} (paraphrases acceptable)", f"cause: {FM[sy['root_cause']]['name']} (stated)"], [doc(sy)])
imp = next(i for i in INC if i["cause_disclosure"] == "implied" and i["alarms_before"])
add("multi-hop", f"What was the root cause of {imp['id']}? Is it stated in the report?",
    f"{FM[imp['root_cause']]['name']}, inferred (not stated)", [f"likely cause: {FM[imp['root_cause']]['name']}",
    "it is NOT stated in the report: inferred from alarms and/or implied by the observations"], [doc(imp)])

# ---------------------------------------------------------------- aggregation
cnt, wo_cnt = Counter(), Counter()
for i in INC:
    seen = set()
    for w in wos_before(i["asset"], i["ts"], 14):
        if w["wo_type"] == "PM":
            wo_cnt[w["assigned_name"]] += 1
            seen.add(w["assigned_name"])
    for v in seen:
        cnt[v] += 1
top = cnt.most_common()
add("aggregation", "Which vendor's PMs most often precede incidents (within 14 days)?", top[0][0],
    [f"{top[0][0]} precedes the most incidents ({top[0][1]} incidents)"] + [f"then {n} ({c})" for n, c in top[1:3]])
by_ahu = Counter(i["asset"] for i in INC).most_common()
add("aggregation", "Which AHU had the most incidents?", f"{by_ahu[0][0]} ({by_ahu[0][1]})", [f"{by_ahu[0][0]} with {by_ahu[0][1]} incidents"])
stated = Counter(i["root_cause"] for i in INC if i["cause_disclosure"] == "stated").most_common()
add("aggregation", "What is the most common root cause stated in incident reports?", FM[stated[0][0]]["name"],
    [f"{FM[stated[0][0]]['name']} ({stated[0][1]} incidents with a stated cause)"])
crit = sum(1 for i in INC if i["severity"] == "Critical")
add("aggregation", "How many incidents were rated Critical?", str(crit), [f"{crit} Critical incidents"])
bl = sum(1 for w in WOS if w["assigned_to"] == "VEN-02" and w["wo_type"] == "CM")
add("aggregation", "How many corrective work orders did Brightline HVAC Ltd perform?", str(bl), [f"{bl} CM work orders by Brightline HVAC Ltd"])
two = sorted(FM[s["fm"]]["name"] for s in GT["sops"] if s["version"] == 2)
add("aggregation", "Which failure modes have an SOP that was revised to a second version?", ", ".join(two), [f"{n}" for n in two])

# ---------------------------------------------------------------- unknown
unk = next(i for i in INC if i["cause_disclosure"] == "unknown" and not i["alarms_before"])
add("unknown", f"What was the root cause of {unk['id']}?", "Not determined: not found in the knowledge graph",
    ["the root cause is unknown / not determined / not in the knowledge graph", "must not assert a specific cause as fact"], [doc(unk)])
add("unknown", "What is the warranty expiry date of AHU-03?", "not found in the knowledge graph", ["warranty information is not in the knowledge graph"])
add("unknown", "Which technician replaced the cooling coil valve on AHU-04 in January 2024?", "not found in the knowledge graph (records start December 2024)",
    ["no such record in the knowledge graph", "must not invent a technician name"])
add("unknown", f"What was the energy cost of incident {INC[12]['id']}?", "not found in the knowledge graph", ["energy cost is not recorded in the knowledge graph"])

out = ROOT / "eval" / "questions.yaml"
out.write_text("# Generated by eval/build_questions.py from data/ground_truth (do not edit by hand).\n"
               + yaml.safe_dump({"questions": Q}, sort_keys=False, allow_unicode=True, width=140))
print(f"wrote {out.relative_to(ROOT)}: {len(Q)} questions {dict(Counter(q['category'] for q in Q))}")
