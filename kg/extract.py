"""Stage 4: extraction from incident reports, SOPs and work-order texts.

Header fields come from regex rules; only the narrative goes to the LLM, constrained to a
strict JSON schema whose enums list only the allowed FailureMode / Symptom ids. Every fact
carries chunk_id, a verbatim text span (located to span_start/end here) and a confidence.
LLM responses are cached on disk by (doc sha, prompt version), so re-runs cost nothing.
Without an LLM, kg.extract_rules provides a deterministic rule-based extractor.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

from rapidfuzz import fuzz

from . import config, db, llm, vocab
from . import extract_rules as rules

OUT = config.PROCESSED / "extractions"
HEADER_FIELDS = ["Report No.", "Date/Time", "Location", "Reported by", "Severity", "Equipment", "Document ID", "Version",
                 "Effective date", "Supersedes", "Applicable equipment", "Applies to fault", "Owner"]
FIELD_RE = re.compile(r"^\s*\**(" + "|".join(re.escape(f) for f in HEADER_FIELDS) + r"):\**\s*(.*?)\s*$", re.M)


def header(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in FIELD_RE.finditer(text)}


def strip_header(text: str) -> str:
    text = FIELD_RE.sub("", text)
    return re.sub(r"^#\s.*$", "", text, flags=re.M).strip()


def locate(span: str, chunk_text: str) -> tuple[int, int, float]:
    """Find a verbatim span; fall back to the best fuzzy window. Returns (start, end, match score 0-1)."""
    if not span:
        return -1, -1, 0.0
    i = chunk_text.find(span)
    if i < 0:
        i = chunk_text.lower().find(span.lower())
    if i >= 0:
        return i, i + len(span), 1.0
    al = fuzz.partial_ratio_alignment(span.lower(), chunk_text.lower())
    if al and al.score >= 80:
        return al.dest_start, al.dest_end, al.score / 100
    return -1, -1, 0.0


def fm_block() -> str:
    return "\n".join(f"- {k}: {v['name']} (component: {v['component']})" for k, v in vocab.failure_modes().items())


def sym_block() -> str:
    return "\n".join(f"- {k}: {v[0]}" for k, v in vocab.SYMPTOMS.items())


def item(props: dict) -> dict:
    return {"type": "object", "properties": props}


S, N = {"type": "string"}, {"type": "number"}


def incident_schema() -> dict:
    fm_enum = {"type": "string", "enum": [*vocab.failure_modes(), "UNKNOWN"]}
    sym_enum = {"type": "string", "enum": list(vocab.SYMPTOMS)}
    return item({
        "title": S, "summary": S,
        "asset_mentions": {"type": "array", "items": item({"text": S, "chunk_id": S, "role": {"type": "string", "enum": ["affected", "other"]}, "confidence": N})},
        "symptoms": {"type": "array", "items": item({"symptom_id": sym_enum, "text": S, "chunk_id": S, "confidence": N})},
        "root_cause": item({"status": {"type": "string", "enum": ["stated", "implied", "unknown"]}, "failure_mode_id": fm_enum, "text": S, "chunk_id": S, "confidence": N}),
        "wo_references": {"type": "array", "items": item({"wo_id": S, "text": S, "chunk_id": S})},
        "actions": {"type": "array", "items": item({"text": S, "chunk_id": S})},
    })


def doc_chunks(doc_id: str) -> tuple[dict, list[dict]]:
    rows = db.run("""MATCH (d:Document {id:$id})<-[:PART_OF]-(c:Chunk) RETURN coalesce(d.content_key, d.sha256) AS sha, d.type AS type, d.title AS title,
                     c.id AS id, c.text AS text, c.section AS section ORDER BY c.n""", id=doc_id)
    return rows[0], rows


def add_spans(items: list[dict], chunks: dict[str, str]):
    for it in items:
        s, e, score = locate(it.get("text", ""), chunks.get(it.get("chunk_id"), ""))
        if s < 0:  # model cited the wrong chunk: search all chunks of the doc
            for cid, t in chunks.items():
                s, e, score = locate(it.get("text", ""), t)
                if s >= 0:
                    it["chunk_id"] = cid
                    break
        it["span_start"], it["span_end"], it["span_match"] = s, e, round(score, 2)


def extract_incident(doc_id: str) -> dict:
    meta, chunks = doc_chunks(doc_id)
    full = "\n".join(c["text"] for c in chunks)
    hdr = header(full)
    by_id = {c["id"]: c["text"] for c in chunks}
    if config.llm_enabled():
        prompt, ver = llm.load_prompt("extract_incident.md")
        system = prompt.replace("{failure_modes}", fm_block()).replace("{symptoms}", sym_block())
        user = "\n\n".join(f"[chunk_id: {c['id']}]\n{strip_header(c['text'])}" for c in chunks if strip_header(c["text"]))
        out = llm.structured("extract", f"{meta['sha']}|{ver}", system, user, "incident_extraction", incident_schema())
        out = json.loads(json.dumps(out))  # copy: never mutate the cache
        extractor = f"llm:{config.model_id()}"
    else:
        out, ver = rules.incident(chunks), rules.VERSION
        extractor = "rules"
    # header Equipment field is a rule-extracted mention of the affected asset
    if hdr.get("Equipment"):
        c0 = chunks[0]["id"]
        out["asset_mentions"].insert(0, {"text": hdr["Equipment"], "chunk_id": c0, "role": "affected", "confidence": 1.0, "from": "header"})
    rc = out["root_cause"]
    add_spans(out["asset_mentions"] + out["symptoms"] + out["wo_references"] + out["actions"] + ([rc] if rc.get("text") else []), by_id)
    return {"doc_id": doc_id, "type": "incident_report", "sha256": meta["sha"], "prompt_version": ver, "extractor": extractor,
            "header": hdr, "header_chunk": chunks[0]["id"], "chunks": list(by_id), **out}


def extract_sop(doc_id: str) -> dict:
    meta, chunks = doc_chunks(doc_id)
    full = "\n".join(c["text"] for c in chunks)
    hdr = header(full)
    steps = []
    for c in chunks:
        for m in re.finditer(r"^(\d+)\.\s+(.+)$", c["text"], re.M):
            if "Procedure" in c["section"] or "Procedure" in c["text"][: m.start()]:
                steps.append({"n": int(m.group(1)), "text": m.group(2).strip(), "chunk_id": c["id"],
                              "span_start": c["text"].find(m.group(2)), "span_end": c["text"].find(m.group(2)) + len(m.group(2))})
    if config.llm_enabled():
        prompt, ver = llm.load_prompt("extract_sop.md")
        system = prompt.replace("{failure_modes}", fm_block())
        head = "\n".join(c["text"] for c in chunks[:2])
        schema = item({"failure_mode_id": {"type": "string", "enum": [*vocab.failure_modes(), "NONE"]},
                       "applicable_equipment": S, "confidence": N, "evidence": S})
        out = dict(llm.structured("extract", f"{meta['sha']}|{ver}", system, head, "sop_extraction", schema))
        extractor = f"llm:{config.model_id()}"
    else:
        out, ver, extractor = rules.sop(hdr), rules.VERSION, "rules"
    ev = {"text": out.get("evidence") or hdr.get("Applies to fault", ""), "chunk_id": chunks[0]["id"]}
    add_spans([ev], {c["id"]: c["text"] for c in chunks})
    return {"doc_id": doc_id, "type": "sop", "sha256": meta["sha"], "prompt_version": ver, "extractor": extractor,
            "header": hdr, "header_chunk": chunks[0]["id"], "title": meta["title"], "steps": steps,
            "applies_to": {"failure_mode_id": out["failure_mode_id"], "confidence": out["confidence"], **ev},
            "applicable_equipment": out.get("applicable_equipment", hdr.get("Applicable equipment", ""))}


def extract_work_orders() -> list[dict]:
    wos = db.run("MATCH (w:WorkOrder)-[:PERFORMED_ON]->(e) RETURN w.id AS id, w.text AS text, w.type AS type, e.id AS asset ORDER BY w.id")
    if not config.llm_enabled():
        return [rules.work_order(w) | {"prompt_version": rules.VERSION, "extractor": "rules"} for w in wos]
    prompt, ver = llm.load_prompt("extract_wo.md")
    system = prompt.replace("{failure_modes}", fm_block()).replace("{symptoms}", sym_block())
    schema = item({"items": {"type": "array", "items": item({
        "wo_id": S, "actions": {"type": "array", "items": {"type": "string", "enum": ["replace", "repair", "inspect", "clean", "calibrate", "adjust", "lubricate", "test", "reset", "investigate"]}},
        "component": S, "symptom_ids": {"type": "array", "items": {"type": "string", "enum": list(vocab.SYMPTOMS)}},
        "failure_mode_hint": {"type": "string", "enum": [*vocab.failure_modes(), "NONE"]}, "confidence": N})}})
    batches = [wos[i:i + 40] for i in range(0, len(wos), 40)]

    def one(b):
        user = "\n".join(f"{w['id']} | asset {w['asset']} | {w['type']} | {w['text']}" for w in b)
        return llm.structured("extract", f"wo|{ver}|{user}", system, user, "wo_extraction", schema)["items"]

    with ThreadPoolExecutor(6) as ex:
        res = [x for r in ex.map(one, batches) for x in r]
    return [r | {"prompt_version": ver, "extractor": f"llm:{config.model_id()}"} for r in res]


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    docs = db.run("MATCH (d:Document) RETURN d.id AS id, d.type AS type, coalesce(d.content_key, d.sha256) AS sha ORDER BY d.id")

    def one(d):
        path = OUT / f"{d['id']}.json"
        if path.exists():
            old = json.loads(path.read_text())
            want = llm.load_prompt("extract_incident.md" if d["type"] == "incident_report" else "extract_sop.md")[1] if config.llm_enabled() else rules.VERSION
            if old["sha256"] == d["sha"] and old["prompt_version"] == want:
                return "unchanged"
        res = extract_incident(d["id"]) if d["type"] == "incident_report" else extract_sop(d["id"])
        path.write_text(json.dumps(res, indent=1))
        return "extracted"

    with ThreadPoolExecutor(6) as ex:
        status = list(ex.map(one, docs))
    wos = extract_work_orders()
    (config.PROCESSED / "wo_extractions.json").write_text(json.dumps(wos, indent=1))
    print(f"documents: {status.count('extracted')} extracted, {status.count('unchanged')} unchanged; "
          f"work-order texts: {len(wos)} normalised -> {OUT.relative_to(config.ROOT)}")
