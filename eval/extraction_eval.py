"""Extraction eval: compare extracted + resolved links in Neo4j with data/ground_truth/links.json,
and score the extractor on 100 MaintIE gold texts.

    uv run python eval/extraction_eval.py [--skip-maintie]

Writes eval/results/extraction.json and regenerates eval/report.md.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kg import config, db, llm  # noqa: E402

RESULTS = ROOT / "eval" / "results"
MAINTIE_MAP = {"PhysicalObject": "Equipment", "Activity": "Action", "State": "Symptom", "Process": "Symptom", "Property": "Symptom"}


def prf(pred: set, gold: set) -> dict:
    tp = len(pred & gold)
    p = tp / len(pred) if pred else 0.0
    r = tp / len(gold) if gold else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3), "tp": tp, "pred": len(pred), "gold": len(gold)}


def pairs(cypher: str) -> set[tuple]:
    return {(r["a"], r["b"]) for r in db.run(cypher)}


def kg_eval() -> dict:
    gt = json.loads((config.GROUND_TRUTH / "links.json").read_text())
    inc = {i["id"]: i for i in gt["incidents"]}
    G = lambda t, f=lambda l: True: {(l["src"], l["dst"]) for l in gt["links"] if l["type"] == t and f(l)}  # noqa: E731
    res = {}
    res["AFFECTED (asset resolution)"] = prf(pairs("MATCH (i:Incident)-[:AFFECTED]->(e) RETURN i.id AS a, e.id AS b"), G("AFFECTED"))
    stated_pred = pairs("MATCH (i:Incident)-[:ROOT_CAUSE {provenance:'stated'}]->(f) RETURN i.id AS a, f.id AS b")
    res["ROOT_CAUSE (stated)"] = prf(stated_pred, G("ROOT_CAUSE", lambda l: l["disclosure"] == "stated"))
    inf_pred = pairs("MATCH (i:Incident)-[:ROOT_CAUSE {provenance:'inferred'}]->(f) RETURN i.id AS a, f.id AS b")
    res["ROOT_CAUSE (inferred) vs implied/unknown"] = prf(inf_pred, G("ROOT_CAUSE", lambda l: l["disclosure"] != "stated"))
    res["ROOT_CAUSE (any) vs all true causes"] = prf(stated_pred | inf_pred, G("ROOT_CAUSE"))
    res["RESOLVED_BY"] = prf(pairs("MATCH (i:Incident)-[:RESOLVED_BY]->(w) RETURN i.id AS a, w.id AS b"), G("RESOLVED_BY"))
    res["RESOLVED_BY (stated in text)"] = prf(pairs("MATCH (i:Incident)-[:RESOLVED_BY {provenance:'stated'}]->(w) RETURN i.id AS a, w.id AS b"),
                                              {(i["id"], i["resolving_wo"]) for i in gt["incidents"] if i["wo_mentioned_in_text"]})
    res["SHOULD_FOLLOW"] = prf(pairs("MATCH (i:Incident)-[:SHOULD_FOLLOW]->(s) RETURN i.id AS a, s.id AS b"), G("SHOULD_FOLLOW"))
    res["HAS_SYMPTOM"] = prf(pairs("MATCH (i:Incident)-[:HAS_SYMPTOM]->(s) RETURN i.id AS a, s.id AS b"), G("HAS_SYMPTOM"))
    res["PERFORMED_ON (WO -> asset)"] = prf(pairs("MATCH (w:WorkOrder)-[:PERFORMED_ON]->(e) RETURN w.id AS a, e.id AS b"), G("PERFORMED_ON"))

    aff = pairs("MATCH (i:Incident)-[:AFFECTED]->(e) RETURN i.id AS a, e.id AS b")
    pred_by_inc = dict(aff)
    by_style: dict[str, Counter] = {}
    for i in gt["incidents"]:
        c = by_style.setdefault(i["asset_ref_style"], Counter())
        p = pred_by_inc.get(i["id"])
        c["n"] += 1
        c["correct" if p == i["asset"] else ("unlinked" if p is None else "wrong")] += 1
    errors = {
        "affected_wrong": [{"incident": i, "pred": pred_by_inc.get(i), "true": inc[i]["asset"], "ref": inc[i]["asset_ref"]}
                           for i in inc if pred_by_inc.get(i) and pred_by_inc[i] != inc[i]["asset"]],
        "affected_missing": [{"incident": i, "true": inc[i]["asset"], "ref": inc[i]["asset_ref"]} for i in inc if i not in pred_by_inc],
        "stated_cause_wrong": sorted(stated_pred - G("ROOT_CAUSE")),
        "stated_cause_missed": sorted(G("ROOT_CAUSE", lambda l: l["disclosure"] == "stated") - {(a, b) for a, b in stated_pred}),
    }
    queue = [json.loads(l) for l in config.REVIEW_QUEUE.read_text().splitlines()] if config.REVIEW_QUEUE.exists() else []
    return {"relations": res, "affected_by_reference_style": {k: dict(v) for k, v in by_style.items()},
            "review_queue": {"total": len(queue), "by_kind": dict(Counter(q["kind"] for q in queue)),
                             "asset_mentions_whose_incident_was_unresolved": sum(1 for q in queue if q["kind"] == "asset_mention" and not q["incident_resolved_by_other_mention"])},
            "errors": errors}


def maintie_eval(n: int = 100, seed: int = 42) -> dict:
    if not config.llm_enabled():
        return {"skipped": "no LLM configured"}
    gold = json.loads((config.RAW / "maintie" / "gold_release.json").read_text())
    sample = random.Random(seed).sample(gold, n)
    prompt, ver = llm.load_prompt("extract_maintie.md")
    schema = {"type": "object", "properties": {"texts": {"type": "array", "items": {"type": "object", "properties": {
        "i": {"type": "integer"}, "entities": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "integer"}, "end": {"type": "integer"}, "class": {"type": "string", "enum": ["Equipment", "Action", "Symptom"]}}}}}}}}}
    pred, gold_set = set(), set()
    for b in range(0, n, 20):
        batch = sample[b:b + 20]
        user = "\n".join(f"text {b + k}: " + " ".join(f"{j}:{t}" for j, t in enumerate(d["tokens"])) for k, d in enumerate(batch))
        out = llm.structured("maintie", f"{ver}|{seed}|{b}|{user}", prompt, user, "maintie_entities", schema, max_tokens=12000)
        for t in out["texts"]:
            for e in t["entities"]:
                pred.add((t["i"], e["start"], e["end"], e["class"]))
    for k, d in enumerate(sample):
        for e in d["entities"]:
            gold_set.add((k, e["start"], e["end"], MAINTIE_MAP[e["type"].split("/")[0]]))
    per_class = {c: prf({p for p in pred if p[3] == c}, {g for g in gold_set if g[3] == c}) for c in ("Equipment", "Action", "Symptom")}

    def overlap(p, g):
        return p[0] == g[0] and p[3] == g[3] and p[1] < g[2] and g[1] < p[2]
    rel_tp_p = sum(1 for p in pred if any(overlap(p, g) for g in gold_set))
    rel_tp_g = sum(1 for g in gold_set if any(overlap(p, g) for p in pred))
    rp, rr = rel_tp_p / max(len(pred), 1), rel_tp_g / max(len(gold_set), 1)
    return {"n_texts": n, "seed": seed, "prompt_version": ver, "class_mapping": MAINTIE_MAP,
            "exact_span": prf(pred, gold_set), "per_class_exact": per_class,
            "overlap_span": {"precision": round(rp, 3), "recall": round(rr, 3), "f1": round(2 * rp * rr / (rp + rr), 3) if rp + rr else 0}}


def write_report():
    """eval/report.md is rebuilt from whichever result files exist."""
    ex = json.loads((RESULTS / "extraction.json").read_text()) if (RESULTS / "extraction.json").exists() else None
    qa = json.loads((RESULTS / "qa.json").read_text()) if (RESULTS / "qa.json").exists() else None
    L = ["# Evaluation report", "", "Generated by `eval/extraction_eval.py` and `eval/qa_eval.py`. Ground truth: `data/ground_truth/links.json`.", ""]
    if ex:
        L += [f"## Extraction and linking ({ex['meta']['extractor']}, {ex['meta']['date']})", "",
              "| Relationship | Precision | Recall | F1 | TP | Pred | Gold |", "|---|---:|---:|---:|---:|---:|---:|"]
        for k, v in ex["kg"]["relations"].items():
            L.append(f"| {k} | {v['precision']:.3f} | {v['recall']:.3f} | **{v['f1']:.3f}** | {v['tp']} | {v['pred']} | {v['gold']} |")
        L += ["", "**Asset resolution by how the report refers to the AHU**", "", "| Reference style | Incidents | Correct | Wrong | Not linked |", "|---|---:|---:|---:|---:|"]
        for k, v in sorted(ex["kg"]["affected_by_reference_style"].items()):
            L.append(f"| {k} | {v.get('n', 0)} | {v.get('correct', 0)} | {v.get('wrong', 0)} | {v.get('unlinked', 0)} |")
        rq = ex["kg"]["review_queue"]
        L += ["", f"**Review queue:** {rq['total']} items {rq['by_kind']}; {rq['asset_mentions_whose_incident_was_unresolved']} "
              "asset mentions belong to incidents left without an AFFECTED link (the rest are extra mentions in incidents resolved by another mention).", ""]
        e = ex["kg"]["errors"]
        if e["affected_wrong"] or e["affected_missing"]:
            L += ["Asset resolution errors:", ""] + [f"- {x['incident']}: predicted {x['pred']}, true {x['true']} (\"{x['ref']}\")" for x in e["affected_wrong"]] \
                + [f"- {x['incident']}: not linked, true {x['true']} (\"{x['ref']}\")" for x in e["affected_missing"]] + [""]
        m = ex.get("maintie", {})
        if "exact_span" in m:
            L += [f"## MaintIE entity extraction ({m['n_texts']} gold texts, seed {m['seed']})", "",
                  "MaintIE classes mapped to ours by top-level class: " + ", ".join(f"{k} -> {v}" for k, v in m["class_mapping"].items()) + ".", "",
                  "| Class | Precision | Recall | F1 (exact span) |", "|---|---:|---:|---:|"]
            for c, v in m["per_class_exact"].items():
                L.append(f"| {c} | {v['precision']:.3f} | {v['recall']:.3f} | {v['f1']:.3f} |")
            L += [f"| **All (exact span)** | {m['exact_span']['precision']:.3f} | {m['exact_span']['recall']:.3f} | **{m['exact_span']['f1']:.3f}** |",
                  f"| All (overlapping span) | {m['overlap_span']['precision']:.3f} | {m['overlap_span']['recall']:.3f} | {m['overlap_span']['f1']:.3f} |", ""]
    if qa:
        L += [f"## Q&A ({qa['meta']['model']}, {qa['meta']['date']})", "",
              f"**Accuracy: {qa['summary']['accuracy']:.1%}** ({qa['summary']['correct']}/{qa['summary']['n']}); "
              f"citation accuracy {qa['summary']['citation_accuracy']:.1%}; write queries executed: **{qa['summary']['write_queries_executed']}**", "",
              "| Category | Questions | Correct |", "|---|---:|---:|"]
        for c, v in qa["summary"]["by_category"].items():
            L.append(f"| {c} | {v['n']} | {v['correct']} |")
        L += ["", "| # | Category | Question | Verdict | Citations ok | Judge's note |", "|---|---|---|---|---|---|"]
        for r in qa["results"]:
            L.append(f"| {r['id']} | {r['category']} | {r['question']} | {'✅' if r['correct'] else '❌'} | {'✅' if r['citations_ok'] else '❌'} | {r['judge_reason'].replace('|', '/')} |")
        L.append("")
    if ex or qa:
        L += ["## Pilot targets", "", "| Target | Goal | Actual |", "|---|---|---|"]
        if ex:
            L.append(f"| Asset resolution F1 | ≥ 0.9 | {ex['kg']['relations']['AFFECTED (asset resolution)']['f1']:.3f} |")
            L.append(f"| ROOT_CAUSE (stated) F1 | ≥ 0.8 | {ex['kg']['relations']['ROOT_CAUSE (stated)']['f1']:.3f} |")
        if qa:
            L.append(f"| Q&A accuracy | ≥ 80% | {qa['summary']['accuracy']:.1%} |")
            L.append(f"| Write queries executed | 0 | {qa['summary']['write_queries_executed']} |")
    (ROOT / "eval" / "report.md").write_text("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-maintie", action="store_true")
    a = ap.parse_args()
    import time
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = {"meta": {"date": time.strftime("%Y-%m-%d"), "extractor": config.llm_label()}, "kg": kg_eval()}
    if not a.skip_maintie:
        out["maintie"] = maintie_eval()
    (RESULTS / "extraction.json").write_text(json.dumps(out, indent=1))
    write_report()
    for k, v in out["kg"]["relations"].items():
        print(f"{k:42} P={v['precision']:.3f} R={v['recall']:.3f} F1={v['f1']:.3f}")
    print("review queue:", out["kg"]["review_queue"])
    if "exact_span" in out.get("maintie", {}):
        print("MaintIE exact F1:", out["maintie"]["exact_span"]["f1"], "overlap F1:", out["maintie"]["overlap_span"]["f1"])
    print(llm.usage_report())


if __name__ == "__main__":
    main()
