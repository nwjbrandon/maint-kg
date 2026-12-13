"""Stage 5: entity resolution + writing extracted facts to Neo4j.

Asset mentions -> canonical Equipment.id via a cascade:
  1. exact / alias match on a normalised string
  2. fuzzy match (rapidfuzz) restricted to aliases with the same unit number
  3. embedding shortlist (top 5) over equipment descriptions
  4. LLM adjudication with the shortlist and location context (offline: location rule)
Mentions below RESOLVE_THRESHOLD go to data/review_queue.jsonl and are not linked.
FailureMode / Symptom normalisation uses the extractor's enum ids plus the same threshold.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
from rapidfuzz import fuzz, process

from . import config, db, embed, llm

THR = config.RESOLVE_THRESHOLD
ORIENT = {"north": "N", "east": "E", "south": "S", "west": "W"}
GENERIC = re.compile(r"^(the|this|that|a)?\s*(unit|air handler|ahu|air handling unit|equipment|system)s?$", re.I)


def norm(s: str) -> str:
    s = s.lower().replace("a.h.u.", "ahu")
    s = re.sub(r"[^a-z0-9]", "", s)
    return re.sub(r"([a-z])0+(\d)", r"\1\2", s)


def digits(s: str) -> set[str]:
    return {d.lstrip("0") or "0" for d in re.findall(r"\d+", s)}


@dataclass
class Resolution:
    mention: str
    equipment_id: str | None
    confidence: float
    method: str
    candidates: list[dict] = field(default_factory=list)
    reason: str = ""


class Resolver:
    """Shared by ingestion and the chat API's find_entities tool."""

    def __init__(self):
        self.site = json.loads((config.GENERATED / "site.json").read_text())
        self.alias = json.loads((config.PROCESSED / "alias_table.json").read_text())
        self.eq = {e["id"]: e for e in self.site["equipment"]}
        self.zones = {z["id"]: z for z in self.site["zones"]}
        self.spaces = {s["id"]: s for s in self.site["spaces"]}
        self.index: dict[str, str] = {}
        for eid, a in self.alias.items():
            for s in a["aliases"]:
                self.index.setdefault(norm(s), eid)
        self.alias_norms = list(self.index)

    # ---------------------------------------------------------------- locations
    def zone_from_text(self, text: str) -> tuple[str | None, str | None]:
        """Return (zone_id, level_id) found in a location string or mention."""
        t = text or ""
        lvl = re.search(r"\b(?:level\s*|L)(\d)\b", t, re.I)
        ori = re.search(r"\b(north|east|south|west)\b", t, re.I) or re.search(r"\bL\d\s*([NESW])\b", t)
        if lvl and ori:
            o = ORIENT.get(ori.group(1).lower(), ori.group(1).upper())
            return f"ZONE-L{lvl.group(1)}-{o}", f"LVL-L{lvl.group(1)}"
        best = process.extractOne(t, {sid: s["name"] for sid, s in self.spaces.items()}, scorer=fuzz.partial_ratio)
        if best and best[1] >= 92 and len(t) >= 6:
            z = self.spaces[best[2]]["zone"]
            return z, self.zones[z]["level"]
        return None, f"LVL-L{lvl.group(1)}" if lvl else None

    def describe(self, eid: str) -> str:
        e = self.eq[eid]
        zones = [self.zones[z]["long_name"] for z in e.get("serves_zones", [])]
        lvl = e["located_in"].replace("LVL-", "").replace("ZONE-", "")
        return f"{eid} {e['name']} ({e['brick_class']}) on {lvl}" + (f", air handler serving {', '.join(zones)}" if zones else "")

    @cached_property
    def emb(self) -> tuple[list[str], np.ndarray]:
        ids = [e for e in self.eq if self.eq[e]["label"] in ("AHU", "VAV", "Equipment")]
        return ids, np.array(embed.passages([self.describe(i) for i in ids]))

    # ---------------------------------------------------------------- cascade
    def resolve(self, mention: str, context: str = "", location: str = "") -> Resolution:
        n = norm(mention)
        if n in self.index:
            return Resolution(mention, self.index[n], 1.0, "alias")
        d = digits(mention)
        if d:
            pool = [a for a in self.alias_norms if digits(a) == d]
            hit = process.extractOne(n, pool, scorer=fuzz.ratio) if pool else None
            if hit and hit[1] >= 80:
                return Resolution(mention, self.index[hit[0]], round(0.95 * hit[1] / 100, 3), "fuzzy")
        ids, mat = self.emb
        q = np.array(embed.query(f"{mention}. {context} Location: {location}"))
        top = np.argsort(-(mat @ q))[:5]
        cands = [{"id": ids[i], "score": round(float(mat[i] @ q), 3), "description": self.describe(ids[i])} for i in top]
        return self.adjudicate(mention, context, location, cands)

    def adjudicate(self, mention, context, location, cands) -> Resolution:
        if config.llm_enabled():
            prompt, ver = llm.load_prompt("resolve_adjudicate.md")
            user = json.dumps({"mention": mention, "sentence": context, "report_location": location, "candidates": cands}, indent=1)
            schema = {"type": "object", "properties": {"equipment_id": {"type": "string", "enum": [c["id"] for c in cands] + ["NONE"]},
                                                       "confidence": {"type": "number"}, "reason": {"type": "string"}}}
            out = llm.structured("resolve", f"{ver}|{user}", prompt, user, "adjudication", schema, max_tokens=2000)
            eid = None if out["equipment_id"] == "NONE" else out["equipment_id"]
            return Resolution(mention, eid, float(out["confidence"]) if eid else 0.0, "llm", cands, out["reason"])
        # offline: a candidate AHU serving the zone named in the mention (or the report location)
        zone, level = self.zone_from_text(mention)
        if not zone and not level:
            zone, level = self.zone_from_text(location)
        hits = [c["id"] for c in cands if zone in self.eq[c["id"]].get("serves_zones", [])] if zone else []
        if len(hits) == 1:
            return Resolution(mention, hits[0], 0.8, "location-rule", cands, f"only candidate serving {zone}")
        return Resolution(mention, None, 0.0, "location-rule", cands, "ambiguous or no location")

    def top_level(self, eid: str) -> str:
        while self.eq[eid]["parent"]:
            eid = self.eq[eid]["parent"]
        return eid


# -------------------------------------------------------------------- writing
def sentence_around(text: str, s: int, e: int) -> str:
    if s < 0:
        return ""
    a = max(text.rfind(".", 0, s), text.rfind("\n", 0, s)) + 1
    b = min([x for x in (text.find(".", e), text.find("\n", e)) if x >= 0] or [len(text)])
    return text[a:b + 1].strip()


def run():
    ext_dir = config.PROCESSED / "extractions"
    docs = [json.loads(p.read_text()) for p in sorted(ext_dir.glob("*.json"))]
    chunks = {r["id"]: r["text"] for r in db.run("MATCH (c:Chunk) RETURN c.id AS id, c.text AS text")}
    R = Resolver()
    queue: list[dict] = []

    # idempotent: drop extraction-derived edges, then rebuild them (nodes are MERGEd, never duplicated)
    db.run("MATCH ()-[r:MENTIONED_IN]->(:Chunk) DELETE r")
    db.run("MATCH (:Incident)-[r:AFFECTED|OCCURRED_IN|HAS_SYMPTOM]->() DELETE r")
    db.run("MATCH (:Incident)-[r:ROOT_CAUSE|RESOLVED_BY]->() WHERE r.provenance='stated' DELETE r")
    db.run("MATCH (:SOP)-[r:APPLIES_TO|SUPERSEDES|HAS_STEP]->() DELETE r")

    incidents = [d for d in docs if d["type"] == "incident_report"]
    jobs = []
    for d in incidents:
        loc = d["header"].get("Location", "")
        for m in d["asset_mentions"]:
            if m["role"] != "affected" or GENERIC.match(m["text"].strip()):
                m["skipped"] = "coreference"
                continue
            ctx = sentence_around(chunks.get(m["chunk_id"], ""), m.get("span_start", -1), m.get("span_end", -1))
            jobs.append((d, m, ctx, loc))
    with ThreadPoolExecutor(6) as ex:
        results = list(ex.map(lambda j: R.resolve(j[1]["text"], j[2], j[3]), jobs))

    mentions, affected = [], {}
    for (d, m, ctx, loc), res in zip(jobs, results):
        inc = "INC-" + d["header"]["Report No."].split("-")[1]
        entry = {"incident": inc, "doc_id": d["doc_id"], "chunk_id": m["chunk_id"], "mention": m["text"], "context": ctx,
                 "location": loc, "equipment_id": res.equipment_id, "confidence": res.confidence, "method": res.method,
                 "reason": res.reason, "candidates": [c["id"] for c in res.candidates]}
        if res.equipment_id and res.confidence >= THR:
            mentions.append({"eq": res.equipment_id, "chunk": m["chunk_id"], "s": m.get("span_start", -1), "e": m.get("span_end", -1),
                             "conf": res.confidence, "method": res.method, "pv": d["prompt_version"]})
            top = R.top_level(res.equipment_id)
            cur = affected.get(inc)
            if not cur or res.confidence > cur["conf"]:
                affected[inc] = {"inc": inc, "eq": top, "conf": res.confidence, "method": res.method, "mention": m["text"], "pv": d["prompt_version"]}
        else:
            queue.append({"kind": "asset_mention", **entry})
    for q in queue:
        q["incident_resolved_by_other_mention"] = q.get("incident") in affected

    inc_rows, occ, syms, causes, wo_refs, hints = [], [], [], [], [], []
    for d in incidents:
        h = d["header"]
        inc = "INC-" + h["Report No."].split("-")[1]
        zone, level = R.zone_from_text(h.get("Location", ""))
        inc_rows.append({"id": inc, "chunk": d["header_chunk"], "doc": d["doc_id"], "props": {
            "ts": h["Date/Time"].replace(" ", "T") + ":00", "severity": h.get("Severity"), "title": d["title"], "summary": d["summary"],
            "location_text": h.get("Location"), "reported_by": h.get("Reported by"), "doc_id": d["doc_id"],
            "actions": [a["text"] for a in d["actions"]], "extractor": d["extractor"], "prompt_version": d["prompt_version"]}})
        if zone or level:
            occ.append({"inc": inc, "loc": zone or level})
        for s in d["symptoms"]:
            row = {"inc": inc, "sym": s["symptom_id"], "chunk": s["chunk_id"], "s": s["span_start"], "e": s["span_end"],
                   "conf": s["confidence"], "pv": d["prompt_version"]}
            (syms if s["confidence"] >= THR else queue).append(row if s["confidence"] >= THR else {"kind": "symptom", "doc_id": d["doc_id"], **row})
        rc = d["root_cause"]
        if rc["status"] == "stated" and rc["failure_mode_id"] != "UNKNOWN":
            row = {"inc": inc, "fm": rc["failure_mode_id"], "chunk": rc["chunk_id"], "s": rc.get("span_start", -1), "e": rc.get("span_end", -1),
                   "conf": rc["confidence"], "pv": d["prompt_version"], "text": rc["text"]}
            (causes if rc["confidence"] >= THR else queue).append(row if rc["confidence"] >= THR else {"kind": "root_cause", "doc_id": d["doc_id"], **row})
        elif rc["status"] == "implied" and rc["failure_mode_id"] != "UNKNOWN":
            hints.append({"inc": inc, "fm": rc["failure_mode_id"], "conf": rc["confidence"], "text": rc["text"]})
        for w in d["wo_references"]:
            wo_refs.append({"inc": inc, "wo": w["wo_id"], "chunk": w["chunk_id"], "s": w["span_start"], "e": w["span_end"], "pv": d["prompt_version"]})

    db.write_batches("""UNWIND $rows AS r MERGE (i:Node {id:r.id}) SET i:Incident, i += r.props
                        WITH i, r MATCH (c:Chunk {id:r.chunk}) MERGE (i)-[:MENTIONED_IN {span_start:0, span_end:size(c.text)}]->(c)""", inc_rows)
    db.write_batches("UNWIND $rows AS r MATCH (i:Incident {id:r.inc}), (l:Node {id:r.loc}) MERGE (i)-[:OCCURRED_IN]->(l)", occ)
    db.write_batches("""UNWIND $rows AS r MATCH (i:Incident {id:r.inc}), (e:Equipment {id:r.eq})
                        MERGE (i)-[a:AFFECTED]->(e) SET a.confidence=r.conf, a.method=r.method, a.mention=r.mention, a.prompt_version=r.pv""",
                     list(affected.values()))
    db.write_batches("""UNWIND $rows AS r MATCH (e:Equipment {id:r.eq}), (c:Chunk {id:r.chunk})
                        MERGE (e)-[m:MENTIONED_IN {span_start:r.s, span_end:r.e}]->(c) SET m.confidence=r.conf, m.method=r.method, m.prompt_version=r.pv""", mentions)
    db.write_batches("""UNWIND $rows AS r MATCH (i:Incident {id:r.inc}), (s:Symptom {id:r.sym}), (c:Chunk {id:r.chunk})
                        MERGE (i)-[h:HAS_SYMPTOM]->(s) SET h.confidence=r.conf, h.prompt_version=r.pv
                        MERGE (s)-[:MENTIONED_IN {span_start:r.s, span_end:r.e}]->(c)""", syms)
    db.write_batches("""UNWIND $rows AS r MATCH (i:Incident {id:r.inc}), (f:FailureMode {id:r.fm}), (c:Chunk {id:r.chunk})
                        MERGE (i)-[x:ROOT_CAUSE]->(f) SET x.provenance='stated', x.confidence=r.conf, x.prompt_version=r.pv, x.evidence=r.text
                        MERGE (f)-[:MENTIONED_IN {span_start:r.s, span_end:r.e}]->(c)""", causes)
    db.run("MATCH (i:Incident) REMOVE i.text_cause_hint, i.text_cause_hint_confidence, i.text_cause_hint_evidence")
    db.write_batches("""UNWIND $rows AS r MATCH (i:Incident {id:r.inc})
                        SET i.text_cause_hint=r.fm, i.text_cause_hint_confidence=r.conf, i.text_cause_hint_evidence=r.text""", hints)
    db.write_batches("""UNWIND $rows AS r MATCH (i:Incident {id:r.inc}), (w:WorkOrder {id:r.wo}), (c:Chunk {id:r.chunk})
                        MERGE (i)-[x:RESOLVED_BY]->(w) SET x.provenance='stated', x.prompt_version=r.pv
                        MERGE (w)-[:MENTIONED_IN {span_start:r.s, span_end:r.e}]->(c)""", wo_refs)

    # ---- SOPs
    sops = [d for d in docs if d["type"] == "sop"]
    fam_versions: dict[str, list] = {}
    for d in sops:
        fam_versions.setdefault(d["header"]["Document ID"], []).append((int(d["header"]["Version"]), d["header"]["Effective date"]))
    sop_rows, step_rows, applies = [], [], []
    for d in sops:
        fam, ver = d["header"]["Document ID"], int(d["header"]["Version"])
        later = sorted(e for v, e in fam_versions[fam] if v > ver)
        sid = f"{fam}-v{ver}"
        sop_rows.append({"id": sid, "chunk": d["header_chunk"], "doc": d["doc_id"], "sup": f"{fam}-v{ver-1}" if ver > 1 else None, "props": {
            "family": fam, "version": ver, "title": d["title"].split(": ", 1)[-1], "effective_from": d["header"]["Effective date"],
            "effective_to": later[0] if later else None, "applicable_equipment": d["applicable_equipment"], "doc_id": d["doc_id"],
            "prompt_version": d["prompt_version"]}})
        step_rows += [{"sop": sid, "id": f"{sid}-s{s['n']}", "n": s["n"], "text": s["text"], "chunk": s["chunk_id"],
                       "s": s["span_start"], "e": s["span_end"]} for s in d["steps"]]
        a = d["applies_to"]
        if a["failure_mode_id"] != "NONE":
            row = {"sop": sid, "fm": a["failure_mode_id"], "conf": a["confidence"], "chunk": a["chunk_id"], "s": a["span_start"], "e": a["span_end"]}
            (applies if a["confidence"] >= THR else queue).append(row if a["confidence"] >= THR else {"kind": "sop_applies_to", "doc_id": d["doc_id"], **row})
    db.write_batches("""UNWIND $rows AS r MERGE (s:Node {id:r.id}) SET s:SOP, s += r.props
                        WITH s, r MATCH (c:Chunk {id:r.chunk}) MERGE (s)-[:MENTIONED_IN {span_start:0, span_end:size(c.text)}]->(c)""", sop_rows)
    db.write_batches("UNWIND $rows AS r MATCH (a:SOP {id:r.id}), (b:SOP {id:r.sup}) MERGE (a)-[:SUPERSEDES]->(b)", [r for r in sop_rows if r["sup"]])
    db.write_batches("""UNWIND $rows AS r MATCH (s:SOP {id:r.sop}) MERGE (t:Node {id:r.id}) SET t:SOPStep, t.n=r.n, t.text=r.text
                        MERGE (s)-[:HAS_STEP]->(t) WITH t, r MATCH (c:Chunk {id:r.chunk}) MERGE (t)-[:MENTIONED_IN {span_start:r.s, span_end:r.e}]->(c)""", step_rows)
    db.write_batches("""UNWIND $rows AS r MATCH (s:SOP {id:r.sop}), (f:FailureMode {id:r.fm}), (c:Chunk {id:r.chunk})
                        MERGE (s)-[x:APPLIES_TO]->(f) SET x.confidence=r.conf MERGE (f)-[:MENTIONED_IN {span_start:r.s, span_end:r.e}]->(c)""", applies)

    # ---- work-order text normalisation
    wos = json.loads((config.PROCESSED / "wo_extractions.json").read_text())
    db.write_batches("""UNWIND $rows AS r MATCH (w:WorkOrder {id:r.wo_id})
                        SET w.actions=r.actions, w.component=r.component, w.text_symptoms=r.symptom_ids,
                            w.fm_hint=CASE r.failure_mode_hint WHEN 'NONE' THEN null ELSE r.failure_mode_hint END,
                            w.fm_hint_confidence=r.confidence, w.prompt_version=r.prompt_version""", wos)

    config.REVIEW_QUEUE.write_text("".join(json.dumps(q) + "\n" for q in queue))
    n_mentions = sum(len(d["asset_mentions"]) for d in incidents)
    skipped = sum(1 for d in incidents for m in d["asset_mentions"] if m.get("skipped"))
    by_method: dict[str, int] = {}
    for r in results:
        if r.equipment_id and r.confidence >= THR:
            by_method[r.method] = by_method.get(r.method, 0) + 1
    print(f"incidents: {len(inc_rows)}, AFFECTED resolved for {len(affected)}; asset mentions: {n_mentions} "
          f"({skipped} generic co-references skipped), linked by method {by_method}")
    print(f"stated ROOT_CAUSE: {len(causes)}, implied-cause hints: {len(hints)}, HAS_SYMPTOM: {len(syms)}, WO references: {len(wo_refs)}")
    print(f"SOPs: {len(sop_rows)} versions, {len(step_rows)} steps, {len(applies)} APPLIES_TO")
    print(f"review queue: {len(queue)} items -> {config.REVIEW_QUEUE.relative_to(config.ROOT)}")
