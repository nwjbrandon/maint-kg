# API

FastAPI app in `api/main.py`. It runs on :8000; through the web container it is at
`http://localhost:5173/api/…`, because nginx strips the `/api` prefix.

| Method | Path | Returns |
|---|---|---|
| POST | `/chat` | SSE stream (below). Body: `{"messages":[{"role":"user","content":"…"}, …], "session_id": "optional"}`; the last message must be from the user |
| GET | `/node/{id}` | `{node, neighbors:{nodes, edges}, documents}`: the node, up to 100 neighbours (excluding chunks and documents), and the documents that mention it. Work orders and alarms list their CSV row as a document |
| GET | `/document/{id}` | `{id, type, title, path, chunks:[{id, n, section, page, text}]}`. For a `WO-…` or `ALM-…` id, a pseudo-document built from the CSV row |
| GET | `/explore` | The site, levels, zones and equipment as `{nodes, edges}` (102 nodes, 215 edges) |
| GET | `/stats` | Node and relationship counts by type, plus `cypher_guard` counters: `executed`, `rejected`, `write_queries_executed` |
| GET | `/health` | `{"status":"ok","neo4j":true,"llm":"bedrock:global.anthropic.claude-sonnet-5-5"}` |

The UI's node and edge format is `Node {id, label, labels, name, props}` and
`Edge {id: "src|TYPE|dst", source, target, type, props}`.

## `/chat` events

```
event: tool       data: {"name":"run_cypher","args":{"query":"MATCH …"}}
event: token      data: {"text":"The last incident on AHU-03 was INC-0048 …"}
event: graph      data: {"nodes":[…],"edges":[…]}
event: citations  data: [{"doc_id":"DOC-IR-0048","title":"…","chunk_id":"DOC-IR-0048#c0","snippet":"…","page":1}, …]
event: done       data: {"tool_calls":4}
event: error      data: {"message":"…"}          (then done)
```

```bash
curl -N localhost:8000/chat -H 'content-type: application/json' \
  -d '{"messages":[{"role":"user","content":"Which SOP applies to a supply-air temperature fault, and was it followed?"}]}'
```

## The agent

`api/agent.py` runs a streaming tool-use loop:
- the model is Claude Sonnet 5.5 on the configured provider, with `effort: medium`;
- the loop allows at most 8 tool calls per turn, then tells the model to answer with what it has;
- the system prompt (`api/prompts/system.md`) has the rules, the schema and 8 example queries.

The rules:
- cite `[DOC-…]` / `[WO-…]` / `[ALM-…]` right after each claim, and only ids seen in tool results;
- an incident's report is `DOC-IR-NNNN`;
- say whether a cause is stated or inferred, and how confident;
- say "not found in the knowledge graph" rather than guessing;
- for SOP compliance, compare the recorded actions with the steps.

The `graph` event is the subgraph of every node the tools touched or the answer mentions (cap 150).
The `citations` event holds only ids that are both cited in the answer text and backed by a tool
result.

Without an LLM (`offline`), the agent runs `find_entities` + `vector_search` and returns the
evidence it found, with the same events.

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `find_entities` | `text`, `labels?` | Node ids for names in the text: ids, "AHU 3", "the L2 east air handler", failure modes, symptoms, vendors (the ingestion resolver) |
| `asset_history` | `asset_id`, `from?`, `to?` | Time-ordered incidents (cause, resolving WO, `doc_id`), work orders on the asset and its parts, and alarms |
| `incidents_preceded_by_maintenance` | `days`, `asset_type?`, `wo_type?` | `PRECEDED` rows (incident, `incident_doc`, WO, gap, relation, performer) plus counts per vendor or team |
| `similar_incidents` | `incident_id`, `k?` | Ranked by same failure mode, shared symptoms and text-embedding similarity |
| `applicable_sop` | `incident_id?`, `failure_mode_id?`, `at?` | The SOP version in force with its steps, all versions, and for an incident its recorded actions and `incident_doc` |
| `vector_search` | `query`, `k?` | Chunks with score, section, page and the entities they mention |
| `neighborhood` | `node_ids`, `hops` (1–2), `limit?` | Node ids to show in the graph |
| `run_cypher` | `query`, `params?` | Rows from a guarded read-only query |

## Cypher guard (`api/cypher_guard.py`)

1. Strip string literals and comments, then reject any write or admin keyword: `CREATE`, `MERGE`,
   `DELETE`, `DETACH`, `SET`, `REMOVE`, `DROP`, `LOAD CSV`, `FOREACH`, `IN TRANSACTIONS`,
   `CALL dbms…`, APOC write procedures, and others.
2. One statement only.
3. Add `LIMIT 200`, or lower a larger limit to 200.
4. Run in a **READ** transaction with a 10 s timeout. Neo4j refuses writes in a READ transaction
   even if a query got past step 1.

Counters are exposed on `/stats`. The Q&A eval asserts `write_queries_executed == 0`.
