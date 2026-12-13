"""Chat agent tools. Each returns a ToolResult: compact `data` for the model plus the node ids it
touched (for the graph event) and citation candidates (for the citations event)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from rapidfuzz import fuzz

from kg import db, embed, vocab
from kg.extract_rules import ASSET_RE
from kg.resolve import Resolver

from . import cypher_guard

LABEL_ORDER = ["AHU", "VAV", "Fan", "Coil", "Damper", "Filter", "Sensor", "Incident", "WorkOrder", "SOP", "SOPStep", "FailureMode",
               "Symptom", "Alarm", "Vendor", "Team", "Document", "Chunk", "Point", "Site", "Level", "Zone", "Space", "Equipment"]
HIDDEN_PROPS = {"embedding", "aliases", "keywords"}
ID_RE = re.compile(r"\b(?:INC-\d{4}|IR-\d{4}|WO-\d{5}|ALM-\d{5}|SOP-\d{3}(?:-v\d)?|FM-[A-Z]+-[A-Z]+|SYM-[A-Z0-9-]+|ZONE-L\d-[NESW]|LVL-L\d|AHU-0\d(?:-[A-Z]+)?|VAV-0\d-\d|VEN-0\d|TEAM-[A-Z]+|CH-01|BLR-01)\b")


@dataclass
class ToolResult:
    data: Any
    node_ids: set[str] = field(default_factory=set)
    citations: list[dict] = field(default_factory=list)


@lru_cache(maxsize=1)
def resolver() -> Resolver:
    return Resolver()


def primary_label(labels: list[str]) -> str:
    return next((l for l in LABEL_ORDER if l in labels), labels[0] if labels else "Node")


def to_node(n) -> dict:
    labels = [l for l in n.labels if l != "Node"]
    props = {k: v for k, v in dict(n).items() if k not in HIDDEN_PROPS}
    if "text" in props and isinstance(props["text"], str) and len(props["text"]) > 600:
        props["text"] = props["text"][:600] + "…"
    lab = primary_label(labels)
    name = props.get("name") or props.get("title") or props["id"]
    if lab == "Incident":
        name = f"{props['id']}: {props.get('title', '')}"
    elif lab == "WorkOrder":
        name = f"{props['id']} {props.get('type', '')}"
    elif lab == "SOPStep":
        name = f"Step {props.get('n')}"
    elif lab == "Alarm":
        name = f"{props.get('kind', '')} {props['id']}"
    return {"id": props["id"], "label": lab, "labels": labels, "name": name, "props": props}


def to_edge(r, src: str, dst: str) -> dict:
    """Relationship -> UI edge. Endpoint ids are passed explicitly: a relationship returned on its
    own carries start/end nodes without properties, so r.start_node['id'] would be None."""
    return {"id": f"{src}|{r.type}|{dst}", "source": src, "target": dst, "type": r.type, "props": dict(r)}


def chunk_citation(doc_id: str, title: str, chunk_id: str | None, text: str | None, page=None) -> dict:
    return {"doc_id": doc_id, "title": title, "chunk_id": chunk_id, "snippet": (text or "")[:240], "page": page}


def cite_docs_for(ids: list[str]) -> list[dict]:
    """Citation candidates for entities: the chunks they are MENTIONED_IN, plus structured rows."""
    rows = db.read("""UNWIND $ids AS id MATCH (n:Node {id:id})
        OPTIONAL MATCH (n)-[m:MENTIONED_IN]->(c:Chunk)-[:PART_OF]->(d:Document)
        RETURN n.id AS id, labels(n) AS labels, n.source AS source, n.source_row AS row,
               collect(DISTINCT {doc:d.id, title:d.title, chunk:c.id, text:c.text, page:c.page})[..3] AS docs""", ids=list(ids))
    out = []
    for r in rows:
        for d in r["docs"]:
            if d["doc"]:
                out.append(chunk_citation(d["doc"], d["title"], d["chunk"], d["text"], d["page"]))
        if r["source"] in ("work_orders.csv", "alarms.csv"):
            out.append({"doc_id": r["id"], "title": f"{r['id']} ({r['source']} row {r['row']})", "chunk_id": None,
                        "snippet": "", "page": None})
    return out


# ------------------------------------------------------------------ tools
def find_entities(text: str, labels: list[str] | None = None) -> ToolResult:
    R = resolver()
    found: dict[str, dict] = {}

    def add(mention, nid, conf, method):
        if nid and (nid not in found or conf > found[nid]["confidence"]):
            found[nid] = {"mention": mention, "id": nid, "confidence": round(conf, 3), "method": method}

    for m in ID_RE.finditer(text):
        nid = m.group(0).replace("IR-", "INC-")
        add(m.group(0), nid, 1.0, "id")
    for m in ASSET_RE.finditer(text):
        r = R.resolve(m.group(0), text, "")
        add(m.group(0), r.equipment_id, r.confidence, r.method)
    zone, level = R.zone_from_text(text)
    if zone:
        add(zone, zone, 0.9, "location")
    elif level:
        add(level, level, 0.8, "location")
    t = text.lower()
    for fid, fm in vocab.failure_modes().items():
        s = max(fuzz.partial_ratio(fm["name"].lower(), t), fuzz.token_set_ratio(fm["name"].lower(), t))
        if s >= 85:
            add(fm["name"], fid, s / 100, "fuzzy-name")
    for sid, (name, kws) in vocab.SYMPTOMS.items():
        s = max([fuzz.partial_ratio(k, t) for k in kws + [name.lower()]])
        if s >= 90:
            add(name, sid, s / 100 * 0.9, "fuzzy-name")
    for v in db.read("MATCH (n) WHERE n:Vendor OR n:Team RETURN n.id AS id, n.name AS name"):
        if fuzz.partial_ratio(v["name"].lower(), t) >= 90:
            add(v["name"], v["id"], 0.9, "fuzzy-name")
    if found:
        meta = {r["id"]: r for r in db.read("UNWIND $ids AS id MATCH (n:Node {id:id}) RETURN n.id AS id, labels(n) AS labels, coalesce(n.name, n.title, n.id) AS name",
                                            ids=list(found))}
        for nid in list(found):
            if nid not in meta:
                del found[nid]
                continue
            found[nid]["label"] = primary_label([l for l in meta[nid]["labels"] if l != "Node"])
            found[nid]["name"] = meta[nid]["name"]
    res = [f for f in found.values() if not labels or f["label"] in labels or any(l in labels for l in ("Equipment",) if f["label"] in LABEL_ORDER[:7])]
    return ToolResult({"entities": sorted(res, key=lambda x: -x["confidence"])}, {r["id"] for r in res})


def asset_history(asset_id: str, from_: str | None = None, to: str | None = None) -> ToolResult:
    lo, hi = from_ or "0000", (to or "9999") + "Z"
    rows = db.read("""MATCH (a:Equipment {id:$id}) OPTIONAL MATCH (a)-[:HAS_PART*0..2]->(p:Equipment) WITH a, collect(DISTINCT p) AS parts
        CALL (a) { MATCH (i:Incident)-[:AFFECTED]->(a)
                   OPTIONAL MATCH (i)-[rc:ROOT_CAUSE]->(f) OPTIONAL MATCH (i)-[rb:RESOLVED_BY]->(w)
                   RETURN collect(DISTINCT {kind:'incident', id:i.id, ts:i.ts, severity:i.severity, title:i.title, doc_id:i.doc_id,
                          root_cause: CASE WHEN f IS NULL THEN null ELSE f.id + ' (' + rc.provenance + ', conf ' + toString(rc.confidence) + ')' END,
                          resolved_by: w.id}) AS incs }
        CALL (parts) { UNWIND parts AS p MATCH (w:WorkOrder)-[:PERFORMED_ON]->(p) OPTIONAL MATCH (w)-[:PERFORMED_BY]->(v)
                   RETURN collect({kind:'work_order', id:w.id, ts:w.opened, closed:w.closed, type:w.type, asset:p.id, by:v.name, text:w.text}) AS wos }
        CALL (parts) { UNWIND parts AS p MATCH (p)-[:HAS_POINT]->(pt)<-[:ON_POINT]-(al:Alarm)
                   RETURN collect({kind:'alarm', id:al.id, ts:al.ts, alarm:al.kind, point:pt.id}) AS alarms }
        RETURN a.id AS id, a.name AS name, incs + wos + alarms AS events""", id=asset_id)
    if not rows:
        return ToolResult({"error": f"no equipment with id {asset_id}"})
    ev = sorted([e for e in rows[0]["events"] if e.get("id") and lo <= (e["ts"] or "") <= hi], key=lambda e: e["ts"])
    alarms = [e for e in ev if e["kind"] == "alarm"]
    if len(alarms) > 40:  # keep the timeline readable: alarms near incidents + the most recent
        inc_ts = [e["ts"] for e in ev if e["kind"] == "incident"]
        keep = {a["id"] for a in alarms if any(a["ts"][:10] == t[:10] for t in inc_ts)} | {a["id"] for a in alarms[-15:]}
        ev = [e for e in ev if e["kind"] != "alarm" or e["id"] in keep]
    ids = {asset_id} | {e["id"] for e in ev}
    return ToolResult({"asset": rows[0]["id"], "name": rows[0]["name"], "events": ev, "n_alarms_total": len(alarms)},
                      ids, cite_docs_for([e["id"] for e in ev if e["kind"] == "incident"][:12]))


def incidents_preceded_by_maintenance(days: float = 14, asset_type: str | None = None, wo_type: str | None = None) -> ToolResult:
    rows = db.read("""MATCH (w:WorkOrder)-[p:PRECEDED]->(i:Incident)-[:AFFECTED]->(a)
        WHERE p.gap_days <= $days AND ($atype IS NULL OR $atype IN labels(a)) AND ($wtype IS NULL OR w.type = $wtype)
        OPTIONAL MATCH (w)-[:PERFORMED_BY]->(v) OPTIONAL MATCH (w)-[:PERFORMED_ON]->(e)
        OPTIONAL MATCH (i)-[rc:ROOT_CAUSE]->(f)
        RETURN i.id AS incident, i.doc_id AS incident_doc, i.ts AS ts, a.id AS asset, w.id AS wo, w.type AS wo_type, w.text AS wo_text, e.id AS wo_asset,
               v.id AS performer_id, v.name AS performer, p.gap_days AS gap_days, p.relation AS relation,
               collect(DISTINCT f.id + ':' + rc.provenance) AS root_causes ORDER BY ts, gap_days""",
                   days=float(days), atype=asset_type, wtype=wo_type)
    by_perf: dict[str, dict] = {}
    for r in rows:
        b = by_perf.setdefault(r["performer"] or "unknown", {"work_orders": set(), "incidents": set(), "pm_work_orders": set()})
        b["work_orders"].add(r["wo"])
        b["incidents"].add(r["incident"])
        if r["wo_type"] == "PM":
            b["pm_work_orders"].add(r["wo"])
    agg = sorted(({"performer": k, "work_orders": len(v["work_orders"]), "pm_work_orders": len(v["pm_work_orders"]),
                   "incidents_preceded": len(v["incidents"])} for k, v in by_perf.items()), key=lambda x: -x["incidents_preceded"])
    ids = {r["incident"] for r in rows} | {r["wo"] for r in rows} | {r["asset"] for r in rows}
    return ToolResult({"window_days": days, "rows": rows[:120], "n_rows": len(rows), "n_incidents": len({r['incident'] for r in rows}),
                       "by_performer": agg}, set(list(ids)[:120]), cite_docs_for(sorted({r["incident"] for r in rows})[:10]))


def similar_incidents(incident_id: str, k: int = 5) -> ToolResult:
    base = db.read("""MATCH (i:Incident {id:$id}) OPTIONAL MATCH (i)-[:ROOT_CAUSE]->(f) OPTIONAL MATCH (i)-[:HAS_SYMPTOM]->(s)
                      OPTIONAL MATCH (i)-[:MENTIONED_IN]->(:Chunk)-[:PART_OF]->(d:Document)<-[:PART_OF]-(c:Chunk)
                      RETURN collect(DISTINCT f.id) AS fms, collect(DISTINCT s.id) AS syms, collect(DISTINCT c.embedding) AS embs""", id=incident_id)
    if not base or not base[0]["embs"]:
        return ToolResult({"error": f"no incident {incident_id}"})
    b = base[0]
    scores: dict[str, dict] = {}
    for emb in b["embs"]:
        for r in db.read("""CALL db.index.vector.queryNodes('chunk_embedding', 40, $e) YIELD node, score
                            MATCH (i:Incident)-[:MENTIONED_IN]->(:Chunk)-[:PART_OF]->(d:Document)<-[:PART_OF]-(node)
                            WHERE i.id <> $id RETURN i.id AS id, max(score) AS s""", e=emb, id=incident_id):
            scores.setdefault(r["id"], {"text_sim": 0})["text_sim"] = max(scores[r["id"]]["text_sim"], r["s"])
    rows = db.read("""MATCH (i:Incident) WHERE i.id <> $id
        OPTIONAL MATCH (i)-[rc:ROOT_CAUSE]->(f) OPTIONAL MATCH (i)-[:HAS_SYMPTOM]->(s) OPTIONAL MATCH (i)-[:AFFECTED]->(a)
        RETURN i.id AS id, i.doc_id AS doc_id, i.ts AS ts, i.title AS title, a.id AS asset, collect(DISTINCT f.id) AS fms,
               collect(DISTINCT f.id + ':' + rc.provenance) AS causes, collect(DISTINCT s.id) AS syms""", id=incident_id)
    out = []
    for r in rows:
        same_fm = bool(set(r["fms"]) & set(b["fms"]))
        shared = sorted(set(r["syms"]) & set(b["syms"]))
        txt = scores.get(r["id"], {}).get("text_sim", 0)
        score = 0.5 * same_fm + 0.1 * len(shared) + 0.5 * txt
        out.append({"incident": r["id"], "incident_doc": r["doc_id"], "ts": r["ts"], "title": r["title"], "asset": r["asset"], "root_causes": r["causes"],
                    "same_failure_mode": same_fm, "shared_symptoms": shared, "text_similarity": round(txt, 3), "score": round(score, 3)})
    out = sorted(out, key=lambda x: -x["score"])[:k]
    return ToolResult({"incident": incident_id, "failure_modes": b["fms"], "symptoms": b["syms"], "similar": out},
                      {incident_id} | {o["incident"] for o in out}, cite_docs_for([incident_id] + [o["incident"] for o in out]))


def applicable_sop(incident_id: str | None = None, failure_mode_id: str | None = None, at: str | None = None) -> ToolResult:
    inc = None
    if incident_id:
        r = db.read("""MATCH (i:Incident {id:$id}) OPTIONAL MATCH (i)-[rc:ROOT_CAUSE]->(f)
                       OPTIONAL MATCH (i)-[sf:SHOULD_FOLLOW]->(s:SOP)
                       RETURN i.id AS id, i.ts AS ts, i.actions AS actions, i.doc_id AS doc_id,
                              collect(DISTINCT {fm:f.id, provenance:rc.provenance, confidence:rc.confidence}) AS causes, s.id AS sop""", id=incident_id)
        if not r:
            return ToolResult({"error": f"no incident {incident_id}"})
        inc = r[0]
        at = at or inc["ts"]
        causes = [c for c in inc["causes"] if c["fm"]]
        failure_mode_id = failure_mode_id or (sorted(causes, key=lambda c: (c["provenance"] != "stated", -(c["confidence"] or 0)))[0]["fm"] if causes else None)
    if not failure_mode_id:
        return ToolResult({"incident": incident_id, "error": "no root cause (stated or inferred) in the knowledge graph, so no fault-specific SOP applies",
                           "actions_recorded": inc["actions"] if inc else None, "incident_doc": inc["doc_id"] if inc else None}, {incident_id} if incident_id else set(),
                          cite_docs_for([incident_id]) if incident_id else [])
    day = (at or "9999-12-31")[:10]
    rows = db.read("""MATCH (s:SOP)-[:APPLIES_TO]->(f:FailureMode {id:$fm})
        OPTIONAL MATCH (s)-[:HAS_STEP]->(t) OPTIONAL MATCH (s)-[:SUPERSEDES]->(old)
        WITH s, f, old, t ORDER BY t.n
        RETURN s.id AS id, s.title AS title, s.version AS version, s.effective_from AS effective_from, s.effective_to AS effective_to,
               s.doc_id AS doc_id, f.name AS failure_mode, old.id AS supersedes, collect({n:t.n, text:t.text}) AS steps
        ORDER BY s.effective_from""", fm=failure_mode_id)
    in_force = [r for r in rows if r["effective_from"] <= day and (r["effective_to"] is None or day < r["effective_to"])]
    data = {"failure_mode": failure_mode_id, "at": day, "sop_in_force": in_force[0] if in_force else None,
            "all_versions": [{k: r[k] for k in ("id", "version", "effective_from", "effective_to")} for r in rows]}
    ids = {failure_mode_id} | {r["id"] for r in rows}
    cites = cite_docs_for([r["id"] for r in in_force])
    if inc:
        data |= {"incident": inc["id"], "incident_doc": inc["doc_id"], "incident_ts": inc["ts"], "root_causes": inc["causes"],
                 "actions_recorded_in_report": inc["actions"],
                 "note": "Compare actions_recorded_in_report with the SOP steps to judge compliance."}
        ids.add(inc["id"])
        cites = cite_docs_for([inc["id"]]) + cites
    if in_force:
        ids |= {f"{in_force[0]['id']}-s{s['n']}" for s in in_force[0]["steps"] if s["n"]}
    return ToolResult(data, ids, cites)


def vector_search(query: str, k: int = 8) -> ToolResult:
    rows = db.read("""CALL db.index.vector.queryNodes('chunk_embedding', $k, $e) YIELD node, score
        MATCH (node)-[:PART_OF]->(d:Document)
        OPTIONAL MATCH (x)-[:MENTIONED_IN]->(node) WHERE NOT x:Chunk
        RETURN d.id AS doc_id, d.title AS title, node.id AS chunk_id, node.section AS section, node.page AS page, node.text AS text,
               round(score, 3) AS score, collect(DISTINCT x.id)[..12] AS entities ORDER BY score DESC""", k=int(k), e=embed.query(query))
    ids = {e for r in rows for e in r["entities"]}
    return ToolResult({"chunks": [{**r, "text": r["text"][:900]} for r in rows]}, ids,
                      [chunk_citation(r["doc_id"], r["title"], r["chunk_id"], r["text"], r["page"]) for r in rows])


def neighborhood(node_ids: list[str], hops: int = 1, limit: int = 150) -> ToolResult:
    hops = 2 if int(hops) >= 2 else 1
    rows = db.read(f"""MATCH (n:Node) WHERE n.id IN $ids
        MATCH p=(n)-[*1..{hops}]-(m) WHERE NOT m:Chunk AND NOT m:Document AND NOT m:Point
        WITH DISTINCT m LIMIT $limit RETURN m.id AS id""", ids=node_ids, limit=int(limit))
    ids = set(node_ids) | {r["id"] for r in rows}
    return ToolResult({"n_nodes": len(ids), "node_ids": sorted(ids)[:200]}, ids)


def run_cypher(query: str, params: dict | None = None) -> ToolResult:
    try:
        rows = cypher_guard.execute(query, params or {})
    except cypher_guard.CypherRejected as e:
        return ToolResult({"error": f"rejected: {e}"})
    except Exception as e:  # noqa: BLE001
        return ToolResult({"error": f"{type(e).__name__}: {str(e)[:300]}"})
    blob = json.dumps(rows, default=str)
    ids = set(ID_RE.findall(blob))
    return ToolResult({"rows": json.loads(blob)[:200], "n_rows": len(rows)}, ids)


TOOLS = {
    "find_entities": (find_entities, "Resolve names in the user's text (\"AHU 3\", \"the L2 east air handler\", \"supply air temperature fault\", vendor names, ids) to knowledge-graph node ids, using the same resolver as ingestion.",
                      {"text": {"type": "string"}, "labels": {"type": "array", "items": {"type": "string"}, "description": "optional label filter"}}, ["text"]),
    "asset_history": (asset_history, "Time-ordered incidents (with root cause and resolving WO), work orders (on the asset and its parts) and alarms for one equipment id. Dates are ISO strings.",
                      {"asset_id": {"type": "string"}, "from": {"type": "string", "description": "ISO date, inclusive"}, "to": {"type": "string", "description": "ISO date, inclusive"}}, ["asset_id"]),
    "incidents_preceded_by_maintenance": (incidents_preceded_by_maintenance, "Incidents with a work order on the same/part/upstream equipment opened within `days` before them (PRECEDED edges), plus counts per vendor/team.",
                                          {"days": {"type": "number"}, "asset_type": {"type": "string", "description": "label of the affected equipment, e.g. AHU"}, "wo_type": {"type": "string", "enum": ["PM", "CM", "INSP"]}}, []),
    "similar_incidents": (similar_incidents, "Incidents similar to one incident: same failure mode, shared symptoms and text-embedding similarity.",
                          {"incident_id": {"type": "string"}, "k": {"type": "integer"}}, ["incident_id"]),
    "applicable_sop": (applicable_sop, "The SOP version in force (with its steps) for an incident's root cause at the incident time, or for a failure mode at a date. For an incident it also returns the actions recorded in the report, to check compliance.",
                       {"incident_id": {"type": "string"}, "failure_mode_id": {"type": "string"}, "at": {"type": "string", "description": "ISO date"}}, []),
    "vector_search": (vector_search, "Semantic search over document chunks (incident reports, SOPs); returns chunks with the entities they mention.",
                      {"query": {"type": "string"}, "k": {"type": "integer"}}, ["query"]),
    "neighborhood": (neighborhood, "Collect the 1-2 hop neighbourhood of nodes to show in the graph view. Use it when the user wants to see how things connect.",
                     {"node_ids": {"type": "array", "items": {"type": "string"}}, "hops": {"type": "integer", "enum": [1, 2]}, "limit": {"type": "integer"}}, ["node_ids"]),
    "run_cypher": (run_cypher, "Fallback: run one READ-ONLY Cypher query (write keywords are rejected, LIMIT 200 forced, 10 s timeout). Use parameters for values.",
                   {"query": {"type": "string"}, "params": {"type": "object"}}, ["query"]),
}


def tool_specs() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": {"type": "object", "properties": p, "required": req}}
            for n, (_, d, p, req) in TOOLS.items()]


def call(name: str, args: dict) -> ToolResult:
    fn = TOOLS[name][0]
    if name == "asset_history" and "from" in args:
        args = {**args, "from_": args.pop("from")}
    return fn(**args)


def subgraph(ids: list[str], cap: int = 150) -> dict:
    ids = list(dict.fromkeys(ids))[:cap]
    nodes = db.read_raw("MATCH (n:Node) WHERE n.id IN $ids AND NOT n:Chunk RETURN n", ids=ids)
    rels = db.read_raw("""MATCH (a:Node)-[r]->(b:Node) WHERE a.id IN $ids AND b.id IN $ids AND type(r) <> 'MENTIONED_IN'
                          RETURN r, a.id AS src, b.id AS dst""", ids=ids)
    return {"nodes": [to_node(r["n"]) for r in nodes], "edges": [to_edge(r["r"], r["src"], r["dst"]) for r in rels]}
