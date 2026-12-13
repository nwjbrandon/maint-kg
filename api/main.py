"""FastAPI app: /chat (SSE), /node/{id}, /document/{id}, /explore, /stats, /health."""
from __future__ import annotations

import csv
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from kg import config, db

from . import agent, cypher_guard, tools


@asynccontextmanager
async def lifespan(_app):
    try:
        db.apply_schema()
    except Exception as e:  # noqa: BLE001  (Neo4j may still be starting; /health reports it)
        print("schema not applied:", e)
    yield


app = FastAPI(title="Facilities KG chat", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class ChatRequest(BaseModel):
    messages: list[dict]
    session_id: str | None = None


@app.post("/chat")
async def chat(req: ChatRequest):
    if not req.messages or req.messages[-1].get("role") != "user":
        raise HTTPException(400, "last message must be from the user")

    async def gen():
        try:
            async for e in agent.chat(req.messages):
                yield e
        except Exception as exc:  # noqa: BLE001
            yield agent.ev("error", {"message": f"{type(exc).__name__}: {exc}"})
            yield agent.ev("done", {})
    return EventSourceResponse(gen())


@app.get("/node/{node_id:path}")
def node(node_id: str):
    rows = db.read_raw("MATCH (n:Node {id:$id}) RETURN n", id=node_id)
    if not rows:
        raise HTTPException(404, f"no node {node_id}")
    nb = db.read_raw("""MATCH (n:Node {id:$id})-[r]-(m:Node) WHERE NOT m:Chunk AND NOT m:Document
                        RETURN r, m, startNode(r).id AS src, endNode(r).id AS dst LIMIT 100""", id=node_id)
    docs = db.read("""MATCH (n:Node {id:$id})
        OPTIONAL MATCH (n)-[:MENTIONED_IN]->(:Chunk)-[:PART_OF]->(d:Document)
        OPTIONAL MATCH (n)<-[:PART_OF]-(:Chunk)-[:PART_OF]->(d2:Document)
        WITH collect(DISTINCT d) + collect(DISTINCT d2) AS ds UNWIND ds AS d
        RETURN DISTINCT d.id AS doc_id, d.title AS title, d.type AS type""", id=node_id)
    n = tools.to_node(rows[0]["n"])
    if n["props"].get("source") in ("work_orders.csv", "alarms.csv"):
        docs.append({"doc_id": n["id"], "title": f"{n['props']['source']} row {n['props'].get('source_row')}", "type": "structured_row"})
    return {"node": n, "neighbors": {"nodes": [tools.to_node(r["m"]) for r in nb], "edges": [tools.to_edge(r["r"], r["src"], r["dst"]) for r in nb]},
            "documents": docs}


@app.get("/document/{doc_id:path}")
def document(doc_id: str):
    rows = db.read("""MATCH (d:Document {id:$id})<-[:PART_OF]-(c:Chunk)
        RETURN d.id AS id, d.title AS title, d.type AS type, d.path AS path,
               collect({id:c.id, n:c.n, section:c.section, page:c.page, text:c.text}) AS chunks""", id=doc_id)
    if rows:
        r = rows[0]
        r["chunks"] = sorted(r["chunks"], key=lambda c: c["n"])
        return r
    src = db.read("MATCH (n:Node {id:$id}) WHERE n.source IN ['work_orders.csv','alarms.csv'] RETURN n.source AS s, n.source_row AS row", id=doc_id)
    if src:  # structured source row rendered as a one-chunk pseudo-document
        s = src[0]
        with open(config.GENERATED / s["s"], newline="") as f:
            data = list(csv.reader(f))
        header, row = data[0], data[s["row"] - 1]
        text = "\n".join(f"**{h}:** {v}" for h, v in zip(header, row))
        return {"id": doc_id, "title": f"{doc_id}: {s['s']} row {s['row']}", "type": "structured_row", "path": f"data/generated/{s['s']}",
                "chunks": [{"id": f"{doc_id}#row", "n": 0, "section": "Row", "page": None, "text": text}]}
    raise HTTPException(404, f"no document {doc_id}")


@app.get("/explore")
def explore():
    ids = [r["id"] for r in db.read("""MATCH (n) WHERE n:Site OR n:Level OR n:Zone OR n:Equipment RETURN n.id AS id""")]
    return tools.subgraph(ids, cap=1000)


@app.get("/stats")
def stats():
    return db.counts() | {"cypher_guard": cypher_guard.STATS}


@app.get("/health")
def health():
    try:
        db.run("RETURN 1")
        ok = True
    except Exception:  # noqa: BLE001
        ok = False
    return {"status": "ok" if ok else "degraded", "neo4j": ok, "llm": config.llm_label()}
