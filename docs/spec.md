# Facilities Knowledge Graph + Chatbot (AHU pilot)

> The original build spec for the pilot, kept as written. What was actually built, and where it differs, is in [roadmap.md](roadmap.md) and [decisions.md](decisions.md).


## 1. Goal

Build a knowledge graph that links **assets, incident reports, maintenance work orders and SOPs** for a building's air-handling units (AHUs), and a **browser app** where a user:

1. asks questions in a **chatbot** ("What maintenance happened on AHU-3 in the 14 days before its last incident?", "Which SOP applies to a supply-air temperature fault, and was it followed?"),
2. gets a **grounded answer with citations** to the source documents, and
3. sees the **relevant subgraph rendered** next to the chat, where they can click nodes to inspect them and open source documents.

No public dataset links incidents, work orders and SOPs for the same assets. So we build the pilot from **real open asset/fault data** (LBNL + Brick) plus **synthetic documents generated with known ground truth**. That lets us measure extraction and Q&A accuracy before pointing the pipeline at real company data.

## 2. Datasets to download

Put raw downloads in `data/raw/<source>/`. Write `scripts/download_data.py`, which is idempotent (it skips files that are already present and checks sizes) and prints a summary. Do **not** commit raw data; add `data/raw/` to `.gitignore`.

| # | Dataset | Use in this project | Where | License |
|---|---------|--------------------|-------|---------|
| 1 | **LBNL Fault Detection & Diagnostics Datasets** | Asset backbone (Brick `.ttl` semantic models) and fault scenarios that become ground-truth incidents | Landing: https://faultdetection.lbl.gov/data · Catalog with direct ZIP + TTL links: https://catalog.data.gov/dataset/lbnl-fault-detection-and-diagnostics-datasets · DOI: https://doi.org/10.25984/1881324 | CC-BY |
| 2 | **Brick Schema** ontology + examples | Class hierarchy (AHU, VAV, Zone, Point...) and relationship vocabulary (`feeds`, `hasPart`, `hasPoint`, `isLocationOf`) | https://github.com/BrickSchema/Brick (download `Brick.ttl` from the Releases page; see `examples/`) | BSD |
| 3 | **MaintIE** | Gold-annotated maintenance short texts: a benchmark for entity/relation extraction and style reference for synthetic work orders | https://github.com/nlp-tlp/maintie | MIT |
| 4 | **NASA ASRS subset** | Real incident narratives: style reference for synthetic incident reports and a robustness test for the extractor | https://huggingface.co/datasets/NASA-AIML/ASRS | Public (NASA) |
| 5 | *(optional)* **Annotated Maintenance Logbook (MaintNet-derived)** | Extra extraction test set (problem, part, location, action) | https://zenodo.org/records/17815628 | see record |
| 6 | *(optional)* **FAA Service Difficulty Reports** | Part-number entity-resolution practice | https://www.faa.gov/av-info/download_SDR | Public |

Notes:
- The LBNL ZIP is large. Only download the **AHU datasets** (single-duct VAV AHU, multi-zone VAV AHU, and dual-duct AHU if small enough) plus the **Semantic Models `.ttl`** files and the **inventory PDF**. Read the inventory PDF and record the fault list per dataset in `data/processed/lbnl_faults.json`: fault name, affected component, severities, and dates if present.
- Do not commit any dataset that cannot be redistributed. Keep only the download script and processed derivatives.

## 3. Synthetic site and documents (ground truth)

Write `scripts/generate_site.py` (deterministic, `--seed 42`). It builds a fictional site so the graph has realistic structure:

- **Site** "Terminal X" → **Levels** L1–L3 → **Zones** (about 12) → **Spaces**.
- **6 AHUs** (`AHU-01`…`AHU-06`). Each one is mapped to an LBNL AHU dataset/Brick model as its "type template". Give each AHU its sub-components (supply fan, cooling coil, heating coil, OA/RA dampers, filters) and points from the Brick TTL.
- AHUs `feeds` VAVs `feeds` Zones, as in Brick.
- **Vendors/Teams:** 3 vendors and 2 in-house teams.
- **Timeline:** 24 months.

From that site, generate documents with an LLM (Claude) using the LBNL fault list as the causal source of truth:

| Doc type | Count | Format | Content requirements |
|---|---|---|---|
| Incident reports | ~60 | Markdown and ~15 rendered to PDF | Semi-structured header (ID, date/time, location, reported by, severity) plus a free-text narrative in ASRS-like style. Use **inconsistent asset naming** on purpose ("AHU 3", "AHU-03", "air handler serving L2 east"). The root cause is stated in ~60% of them, implied in ~25%, and unknown in ~15%. |
| Work orders | ~250 | CSV (CMMS-style export) | WO id, asset, type (PM/CM/inspection), dates, vendor/team, and a short technician text in MaintIE-style shorthand ("rplc filt", "chk sat sensor"). Some CMs resolve incidents. Some PMs happen shortly before incidents, so there are real temporal patterns to find. |
| SOPs | 12–15 (some with 2 versions) | Markdown | Response procedures for each fault class: ID, version, effective date, applicable equipment, numbered steps. Version 2 supersedes version 1 on a set date. |
| Alarms | ~500 | CSV | Point-level alarms around fault onsets and some noise. |

Write **`data/ground_truth/links.json`** with every true relationship: incident→asset, incident→root-cause fault, incident→resolving WO, incident→SOP version in force, and WO→asset. The generator must **never** leak ground-truth IDs into the document text, except where a real report would have them (such as a WO number referenced in an incident).

## 4. Architecture

```
            ┌──────────────── ingestion (Python) ────────────────┐
LBNL/Brick ─► brick_loader ─┐                                    │
CSV (WO, alarms) ─► structured_loader ─┤                         │
MD/PDF docs ─► parse ─► chunk ─► LLM extract ─► entity resolve ─► Neo4j ◄─ embeddings
                                       └─► temporal linker ──────┘
                                                                   │
Browser (React) ◄── SSE ── FastAPI /chat (Claude agent + tools) ───┘
   chat pane | graph pane | node/doc inspector
```

**Stack** (use these unless there is a strong reason not to; record any change in `PROGRESS.md`):
- Python 3.11+, managed with `uv`.
- **Neo4j 5** Community via Docker, with the APOC plugin. Use Neo4j's native vector index for chunk embeddings.
- `rdflib` for parsing Brick TTL.
- Document parsing: `docling`, falling back to `pypdf` for PDFs. Markdown is parsed directly.
- LLM: **Anthropic API** via the official `anthropic` Python SDK. Model name comes from env `LLM_MODEL` (default `claude-sonnet-5-5`). Use tool use / structured output for all extraction.
- Embeddings: local `sentence-transformers` (`BAAI/bge-small-en-v1.5`), so no second API key is needed.
- Backend: **FastAPI**, streaming responses via SSE.
- Frontend: **Vite + React + TypeScript**, graph rendering with **Cytoscape.js** (`react-cytoscapejs`, `cose-bilkent` or `fcose` layout), and Tailwind for styling.
- `docker-compose.yml` runs neo4j, api and web. One command should bring the whole thing up.

Environment (`.env.example`): `ANTHROPIC_API_KEY`, `LLM_MODEL`, `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `EMBED_MODEL`.

## 5. Graph schema

Nodes (label → key properties; every node has a unique `id`):

```
Site, Level, Zone, Space                 {id, name}
Equipment  (+ sub-label AHU, VAV, Fan, Coil, Damper, Filter, Sensor)  {id, name, brick_class, aliases[]}
Point                                    {id, name, brick_class, unit}
Incident                                 {id, ts, severity, title, summary}
WorkOrder                                {id, type, opened, closed, text}
SOP                                      {id, version, title, effective_from, effective_to}
SOPStep                                  {id, n, text}
FailureMode                              {id, name, component_class}       // seeded from LBNL fault list
Symptom                                  {id, name}
Alarm                                    {id, ts, point_id, kind}
Vendor, Team                             {id, name}
Document                                 {id, type, path, title, sha256}
Chunk                                    {id, text, embedding, page, section}
```

Relationships:

```
(Level)-[:PART_OF]->(Site); (Zone)-[:PART_OF]->(Level); (Space)-[:PART_OF]->(Zone)
(Equipment)-[:HAS_PART]->(Equipment); (Equipment)-[:HAS_POINT]->(Point)
(Equipment)-[:FEEDS]->(Equipment|Zone); (Equipment)-[:LOCATED_IN]->(Space|Zone|Level)
(Incident)-[:AFFECTED]->(Equipment); (Incident)-[:OCCURRED_IN]->(Zone|Level)
(Incident)-[:HAS_SYMPTOM]->(Symptom)
(Incident)-[:ROOT_CAUSE {provenance:'stated'|'inferred', confidence}]->(FailureMode)
(Incident)-[:RESOLVED_BY]->(WorkOrder); (Incident)-[:SHOULD_FOLLOW]->(SOP)   // the version in force at Incident.ts
(Incident)-[:TRIGGERED_BY]->(Alarm); (Alarm)-[:ON_POINT]->(Point)
(WorkOrder)-[:PERFORMED_ON]->(Equipment); (WorkOrder)-[:PERFORMED_BY]->(Vendor|Team)
(SOP)-[:HAS_STEP]->(SOPStep); (SOP)-[:SUPERSEDES]->(SOP); (SOP)-[:APPLIES_TO]->(FailureMode)
(WorkOrder)-[:PRECEDED {gap_days}]->(Incident)        // same or upstream equipment, ≤ 30 days
(any)-[:MENTIONED_IN {span_start, span_end}]->(Chunk)-[:PART_OF]->(Document)
```

Create uniqueness constraints on `id` for every label, plus a vector index on `Chunk.embedding`. Put the schema in `kg/schema.cypher` and apply it on startup.

## 6. Ingestion pipeline (`kg/` package)

Write each stage as a separate idempotent CLI command: `uv run kg <stage>`. Re-running a stage must not duplicate nodes, so use `MERGE` keyed on `id` and skip documents whose `sha256` is unchanged.

1. `kg load-brick`: parse the Brick TTL and the generated site, map Brick classes and relations to the schema above, and load the asset backbone. Build the **alias table**: id → canonical name, Brick label, and generated variants.
2. `kg load-structured`: load work orders, alarms, vendors and teams from CSV. Asset IDs here are canonical (CMMS data is clean). The work order *text* is still run through extraction in stage 4 for symptoms and actions.
3. `kg parse`: parse Markdown/PDF into sections, then chunk by section (merge small sections, split ones over ~800 tokens). Store `Document` and `Chunk` nodes and embed the chunks.
4. `kg extract`: for each incident/SOP document, call the LLM with a **strict JSON schema** that lists only the allowed node and relationship types. Pull the semi-structured header fields with regex/rules first and only send the narrative to the LLM. Every extracted fact must include `chunk_id`, text span and `confidence`. Cache LLM responses on disk by `(doc sha, prompt version)`, so that re-runs cost nothing.
5. `kg resolve`: map extracted asset mentions to canonical `Equipment.id` using:
   - an exact/alias match,
   - then fuzzy matching (`rapidfuzz`),
   - then an embedding shortlist (top 5),
   - then LLM adjudication with the shortlist and location context.

   Mentions below the confidence threshold (default 0.75) go to `data/review_queue.jsonl` and are **not** linked. Do the same for FailureMode and Symptom normalisation.
6. `kg link`:
   - Add `PRECEDED` edges by rule: WO on the same equipment, or on equipment that `FEEDS` it, within 30 days before the incident.
   - Add `SHOULD_FOLLOW` to the SOP version whose effective window contains the incident time and that `APPLIES_TO` the incident's FailureMode.
   - Add `ROOT_CAUSE` with `provenance:'inferred'` only when alarms on a point of the affected component occurred within 2 hours before the incident and no stated cause exists.
7. `kg all`: runs stages 1–6 in order.

## 7. Chat backend (`api/`)

`POST /chat` takes `{messages:[...], session_id}` and streams SSE events:
- `token`: answer text,
- `tool`: tool name and arguments, so the UI can show "Searching graph…",
- `graph`: `{nodes, edges}` subgraph to render,
- `citations`: `[{doc_id, title, chunk_id, snippet, page}]`,
- `done`.

Implement it as a **Claude tool-use agent loop** (maximum 8 tool calls per turn) with these tools:

| Tool | Purpose |
|---|---|
| `find_entities(text, labels?)` | Resolve names in the question ("AHU 3", "the L2 east air handler") to node IDs using the same resolver as ingestion |
| `asset_history(asset_id, from?, to?)` | Incidents, WOs and alarms for an asset, in time order |
| `incidents_preceded_by_maintenance(days=14, asset_type?)` | Templated temporal query |
| `similar_incidents(incident_id, k=5)` | Same FailureMode or symptoms, plus chunk-embedding similarity |
| `applicable_sop(incident_id | failure_mode_id, at?)` | SOP version in force, with its steps |
| `vector_search(query, k=8)` | Chunks plus the entities they mention |
| `neighborhood(node_ids, hops=1..2, limit=150)` | Subgraph for rendering |
| `run_cypher(query, params)` | Fallback. **Read-only**: execute in a read transaction, reject queries containing `CREATE|MERGE|DELETE|SET|REMOVE|DROP|CALL dbms|apoc.*write*`, force a `LIMIT 200` if none is given, 10 s timeout |

System prompt requirements:
- Include the graph schema and 5–8 few-shot Cypher examples.
- Every factual claim must be backed by tool results. Cite documents as `[doc_id]`.
- Distinguish `stated` from `inferred` causes in the answer.
- Say "not found in the knowledge graph" rather than guessing.

After the answer, the backend sends a `graph` event containing the union of all nodes and edges touched by tool calls (capped at 150 nodes).

Other endpoints: `GET /node/{id}` (properties plus 1-hop neighbors), `GET /document/{id}` (rendered text with chunk anchors), `GET /stats`, `GET /health`.

## 8. Frontend (`web/`)

Single page with three panes, responsive:

1. **Chat (left, ~35%)**
   - Message list with streaming answers, rendered as Markdown.
   - Inline citation chips `[INC-0042]` that open the document viewer scrolled to the cited chunk.
   - A collapsible "how I found this" line listing the tool calls.
   - 6 example-question chips on the empty state.
2. **Graph (center)**
   - Cytoscape canvas showing the latest `graph` event.
   - Nodes are coloured by label (with a legend) and edges are labelled.
   - `ROOT_CAUSE` edges are drawn dashed when `provenance` is `inferred`.
   - Controls: fit, re-layout, toggle node labels by type, and a time slider that filters events (Incident, WorkOrder, Alarm) by date.
   - Double-clicking a node expands its neighbors via `/node/{id}`.
3. **Inspector (right, collapsible)**
   - Properties of the selected node, a list of its documents, and the document viewer.

Also provide an **"Explore" tab** that shows the whole asset hierarchy (Site → Level → Zone ← AHU → VAV), so users can browse the graph without chatting.

## 9. Evaluation (`eval/`)

- `eval/extraction_eval.py`: compares extracted and resolved links in Neo4j against `data/ground_truth/links.json`. Reports precision, recall and F1 per relationship type, plus the size of the review queue. Also runs the extractor on 100 MaintIE gold texts and reports entity F1 (map MaintIE classes to ours where possible, and document the mapping).
- `eval/questions.yaml`: about 30 questions, with expected answer facts derived from the ground truth. They should cover:
  - single-hop lookups,
  - temporal questions,
  - multi-hop questions (incident → SOP → step),
  - aggregation ("which vendor's PMs most often precede incidents?"),
  - questions whose correct answer is "unknown".
- `eval/qa_eval.py`: runs the questions through `/chat`. It uses an LLM judge to check answer facts against expected ones and to check that citations point at the right docs. It writes `eval/report.md`.

Targets for the pilot (report actual numbers; don't tune the generator to hit them):
- asset resolution F1 ≥ 0.9,
- ROOT_CAUSE (stated) F1 ≥ 0.8,
- Q&A accuracy ≥ 80%,
- zero write queries executed.

## 10. Repo layout

```
.
├── README.md                # this file
├── PROGRESS.md              # agent's running log
├── docker-compose.yml
├── .env.example
├── pyproject.toml
├── scripts/  download_data.py  generate_site.py  generate_docs.py
├── kg/       __init__.py  cli.py  schema.cypher  brick_loader.py  structured_loader.py
│             parse.py  extract.py  prompts/  resolve.py  link.py  embed.py  db.py
├── api/      main.py  agent.py  tools.py  cypher_guard.py  prompts/system.md
├── web/      (Vite React TS app)
├── eval/     extraction_eval.py  qa_eval.py  questions.yaml
├── data/     raw/ (gitignored)  processed/  generated/  ground_truth/
└── tests/    unit tests for the resolver, Cypher guard, linker rules, and chunker
```

## 11. Milestones and acceptance checks

| # | Milestone | Done when |
|---|-----------|-----------|
| M1 | Scaffold, Docker Neo4j, schema | `docker compose up neo4j` works and `kg schema` applies the constraints and vector index |
| M2 | Data download | `download_data.py` fetches datasets 1–4 and `lbnl_faults.json` exists |
| M3 | Synthetic site and documents | Generated docs and `links.json` exist; a spot-check of 5 incidents shows the naming inconsistency and causes as specified |
| M4 | Backbone and structured load | Neo4j shows Site→Level→Zone, 6 AHUs with parts/points, and WOs linked to equipment |
| M5 | Parse, extract, resolve, link | `kg all` runs end to end, re-running creates 0 new nodes, and the review queue is written |
| M6 | Extraction eval | `eval/report.md` has the per-relationship scores |
| M7 | Chat API | The example questions in §1 return cited answers via `curl` SSE; the Cypher guard unit tests pass |
| M8 | Web UI | `docker compose up` gives a working chat, graph rendering, citations opening documents, and node expansion |
| M9 | Q&A eval | `qa_eval.py` report is generated, with failures analysed in `PROGRESS.md` |

## 12. Constraints

- Never send real company documents to any API in this pilot. Use only the open and synthetic data listed above.
- Every graph fact must be traceable to a `Chunk` (via `MENTIONED_IN`) or to a structured source row.
- The chatbot must be **read-only** against the database.
- Prompts live in files under `prompts/` and are versioned, with the prompt version stored on each extracted fact.
- Keep LLM cost visible: log tokens per stage and print a total at the end of `kg all`.

## 13. Later (out of scope for the pilot)

- Swap the synthetic docs for the real CMMS export, incident reports and SOP library. The asset IDs should then come from the real asset register / BIM (IFC `GlobalId`).
- Add a reviewer UI for `review_queue.jsonl`.
- Add live alarm streaming from the BMS.
- Add authentication and role-based access.
