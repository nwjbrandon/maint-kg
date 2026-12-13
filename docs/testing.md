# Testing

## Unit tests (`make test`)

42 pytest tests. Tests that need Neo4j skip themselves when it isn't reachable (`tests/conftest.py`).
The resolver tests force the offline provider, so no test calls an LLM.

| File | Covers |
|---|---|
| `tests/test_cypher_guard.py` | 14 write/admin queries rejected (CREATE, DETACH DELETE, SET, REMOVE, MERGE, DROP, `CALL dbms`, APOC writes, LOAD CSV, FOREACH, lower case, two statements, `IN TRANSACTIONS`). Keywords inside strings, comments or property names are allowed. LIMIT is forced and capped. A READ transaction blocks writes even when the guard is bypassed. Reads run. `api.main` imports |
| `tests/test_resolver.py` | Alias forms ("AHU 3", "ahu3", "Air Handling Unit 5", "VAV 03-2"). Fuzzy matching needs the same unit number. Normalisation. Generic co-references are skipped. Zone from location text. Offline location adjudication |
| `tests/test_linker.py` | Builds a small `T-` graph and deletes it afterwards. Checks: inferred cause from an alarm within 2 h; no inferred cause when one is stated; PRECEDED for same/part/upstream equipment within 30 days; the SOP version in force; RESOLVED_BY as the first CM within 48 h; `link` is idempotent |
| `tests/test_chunker.py` | Heading sections, merging small sections, splitting large ones, text order preserved, PDF bullet unwrapping |

`make typecheck` type-checks the frontend.

## Acceptance checks

These are the spec's milestone checks and how to re-run them:

| Check | Command | Expect |
|---|---|---|
| Schema | `uv run kg schema` | constraints + `chunk_embedding` vector index (`SHOW INDEXES`) |
| Idempotent pipeline | `make kg` twice | `nodes N -> N (+0)` and 0 new LLM calls on the second run |
| Extraction quality | `make eval-extraction` | [eval/report.md](../eval/report.md) per-relationship table; compare with [evaluation.md](evaluation.md) |
| Chat over SSE | `curl -N localhost:8000/chat …` (see [api.md](api.md)) | `tool` → `token` … → `graph` → `citations` → `done` |
| Read-only chat | `make eval-qa` | `write_queries_executed: 0` |
| Web UI | open :5173, ask an example question, click a citation chip, double-click a node | answer with chips, graph renders, document opens at the chunk, neighbours merge in |

## After a change

| Changed | Run |
|---|---|
| `kg/parse.py` chunking or PDF handling | bump `PARSER_VERSION` (and `PDF_PARSER_VERSION` if PDF text changes), then `make kg`, `make eval-extraction` |
| A prompt in `kg/prompts/` | bump its `version:`, then `make kg`, `make eval-extraction` |
| `kg/link.py` or `kg/resolve.py` | `make test`, `make kg`, `make eval-extraction` |
| `api/` tools, agent or system prompt | `make test`, rebuild the API (`docker compose up -d --build api`), `make eval-qa` |
| `web/` | `make typecheck`, rebuild the web container, click through the UI |
| The graph (any of the above) | `make dump` and commit `db/neo4j.dump` |

The Q&A eval makes about 30 chat runs plus 30 judge calls. Run it when the agent or the tools
change, not on every edit.
