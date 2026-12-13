"""Neo4j access helpers."""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, Iterable

from neo4j import GraphDatabase, Driver

from . import config

_driver: Driver | None = None


def driver() -> Driver:
    global _driver
    if _driver is None:
        _driver = GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))
    return _driver


@contextmanager
def session(**kw):
    with driver().session(**kw) as s:
        yield s


def run(query: str, **params) -> list[dict]:
    with session() as s:
        return [r.data() for r in s.run(query, **params)]


def read(query: str, timeout: float | None = None, **params) -> list[dict]:
    """Execute in a read transaction (used by the chat API)."""
    def work(tx):
        return [r.data() for r in tx.run(query, **params)]
    with session(default_access_mode="READ") as s:
        if timeout:
            from neo4j import unit_of_work
            return s.execute_read(unit_of_work(timeout=timeout)(work))
        return s.execute_read(work)


def read_raw(query: str, **params) -> list:
    """Read transaction returning neo4j Records (Node/Relationship objects kept)."""
    with session(default_access_mode="READ") as s:
        return s.execute_read(lambda tx: list(tx.run(query, **params)))


def write_batches(query: str, rows: Iterable[dict], size: int = 500) -> int:
    rows = list(rows)
    with session() as s:
        for i in range(0, len(rows), size):
            s.run(query, rows=rows[i : i + size]).consume()
    return len(rows)


def apply_schema() -> int:
    text = (config.ROOT / "kg" / "schema.cypher").read_text()
    text = re.sub(r"//.*", "", text)
    stmts = [s.strip() for s in text.split(";") if s.strip()]
    with session() as s:
        for st in stmts:
            s.run(st).consume()
    return len(stmts)


def node_count() -> int:
    return run("MATCH (n) RETURN count(n) AS c")[0]["c"]


def counts() -> dict[str, Any]:
    labels = run("MATCH (n) UNWIND labels(n) AS l WITH l WHERE l <> 'Node' RETURN l, count(*) AS c ORDER BY l")
    rels = run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY t")
    nodes = run("MATCH (n) RETURN count(n) AS c")[0]["c"]  # labels overlap (Equipment + AHU), so not sum(labels)
    return {"nodes": nodes, "labels": {r["l"]: r["c"] for r in labels}, "relationships": {r["t"]: r["c"] for r in rels}}
