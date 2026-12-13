"""Read-only guard for the chatbot's run_cypher fallback.

Three layers: (1) reject queries containing write or admin keywords (after stripping comments
and string literals, so a keyword inside a quoted value is not a false positive but a keyword in
code always is); (2) force a LIMIT; (3) run in a READ transaction with a timeout, which Neo4j
itself refuses to write in. Every executed query's summary is checked for updates and counted.
"""
from __future__ import annotations

import re

MAX_ROWS = 200
TIMEOUT_S = 10.0
FORBIDDEN = [
    r"\bCREATE\b", r"\bMERGE\b", r"\bDELETE\b", r"\bDETACH\b", r"\bSET\b", r"\bREMOVE\b", r"\bDROP\b",
    r"\bLOAD\s+CSV\b", r"\bFOREACH\b", r"\bIN\s+TRANSACTIONS\b", r"\bCALL\s+dbms\b", r"\bdb\.create\b",
    r"\bdb\.index\.fulltext\.(create|drop)", r"\bapoc\.[\w.]*(create|merge|write|delete|refactor|periodic|load|export|import|trigger|cypher\.run|do\.)",
    r"\bGRANT\b", r"\bREVOKE\b", r"\bALTER\b", r"\bSTART\s+DATABASE\b", r"\bSTOP\s+DATABASE\b", r"\bSHOW\s+USERS?\b",
]
_FORBIDDEN = re.compile("|".join(FORBIDDEN), re.I)


class CypherRejected(ValueError):
    pass


def strip_literals(q: str) -> str:
    q = re.sub(r"//[^\n]*", " ", q)
    q = re.sub(r"/\*.*?\*/", " ", q, flags=re.S)
    q = re.sub(r"'(?:\\.|[^'\\])*'", "''", q)
    q = re.sub(r'"(?:\\.|[^"\\])*"', '""', q)
    return q


def check(query: str) -> str:
    """Return the query to execute (with LIMIT enforced) or raise CypherRejected."""
    if not query or not query.strip():
        raise CypherRejected("empty query")
    code = strip_literals(query)
    m = _FORBIDDEN.search(code)
    if m:
        raise CypherRejected(f"read-only: '{m.group(0)}' is not allowed")
    if ";" in code.strip().rstrip(";"):
        raise CypherRejected("only one statement is allowed")
    q = query.strip().rstrip(";")
    if not re.search(r"\bLIMIT\b", code, re.I):
        q += f"\nLIMIT {MAX_ROWS}"
    else:
        q = re.sub(r"\bLIMIT\s+(\d+)", lambda mm: f"LIMIT {min(int(mm.group(1)), MAX_ROWS)}", q, flags=re.I)
    return q


STATS = {"executed": 0, "rejected": 0, "write_queries_executed": 0}


def execute(query: str, params: dict | None = None) -> list[dict]:
    from neo4j import unit_of_work

    from kg import db
    try:
        q = check(query)
    except CypherRejected:
        STATS["rejected"] += 1
        raise

    @unit_of_work(timeout=TIMEOUT_S)
    def work(tx):
        res = tx.run(q, **(params or {}))
        rows = [r.data() for r in res]
        if res.consume().counters.contains_updates:
            STATS["write_queries_executed"] += 1
        return rows

    with db.session(default_access_mode="READ") as s:
        rows = s.execute_read(work)
    STATS["executed"] += 1
    return rows[:MAX_ROWS]
