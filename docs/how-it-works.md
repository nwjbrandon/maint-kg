# How it works

Three loops: **build** the graph from files, **serve** questions from it, **evaluate** both against
the ground truth. The example below follows one real incident, INC-0048, through all three.

## 1. Build

`make kg` runs `kg all`, six stages in order. Each stage owns its nodes and edges, deletes and
rewrites them, so re-running changes nothing (`nodes 1635 -> 1635 (+0)`).

| Stage | Command | Reads | Writes |
|---|---|---|---|
| 1 | `kg schema` | `kg/schema.cypher` | constraints, indexes |
| 2 | `kg load-brick` | `Brick.ttl`, `site.json`, `lbnl_faults.json` | Site/Level/Zone/Space, Equipment, Point, FailureMode, Symptom, alias table |
| 3 | `kg load-structured` | `work_orders.csv`, `alarms.csv`, `vendors.csv` | WorkOrder, Alarm, Vendor, Team + their edges |
| 4 | `kg parse` | incident and SOP Markdown/PDF | Document, Chunk (+ embeddings) |
| 5 | `kg extract` → `kg resolve` | chunks | extraction JSON; Incident, SOP, SOPStep; AFFECTED, HAS_SYMPTOM, stated ROOT_CAUSE, MENTIONED_IN … |
| 6 | `kg link` | the graph | TRIGGERED_BY, inferred ROOT_CAUSE / RESOLVED_BY, SHOULD_FOLLOW, PRECEDED |

**Worked example: `IR-0048.md`.** The report says:

> At 15:29 **AH-3** alarmed for Level 2 East. On arrival I found SAT sat well above setpoint …
> Hot complaints came in from East Concourse 2 … Zone RH was above 65% …
>
> **Root Cause:** A chilled water valve was stuck, held at 25% and not responding to BMS commands.

1. **Parse** splits it into a header + narrative chunk and an actions/root-cause chunk, and embeds both.
2. **Extract** (Claude, structured output, prompt `extract_incident.md@1`) returns:
   - asset mention "AH-3", confidence 0.95, with its character span;
   - symptoms `SYM-SAT-HIGH`, `SYM-ZONE-HOT`, `SYM-HUMID`, each with its span;
   - root cause `FM-CCV-STUCK`, status `stated`, with the sentence as evidence.

   The extractor never sees equipment ids. It picks failure modes and symptoms from enums.
3. **Resolve.** "AH-3" is not in the alias table. The fuzzy matcher compares ids with the same
   digits and links `AHU-03` (method `fuzzy`, confidence 0.81). The location "Level 2 East"
   becomes `OCCURRED_IN ZONE-L2-E`. The stated cause becomes
   `ROOT_CAUSE {provenance:'stated', confidence:0.95}`.
4. **Link:**
   - three alarms on AHU-03's points within 2 h before 15:29 become `TRIGGERED_BY`;
   - the first CM work order on AHU-03 within 48 h, WO-10221, becomes
     `RESOLVED_BY {provenance:'inferred'}`;
   - SOP-105 v2, the version in force on 2026-05-26 for a stuck chilled-water valve, becomes
     `SHOULD_FOLLOW`;
   - work orders in the 30 days before become `PRECEDED {gap_days, relation}`.

Every one of these matches `links.json` for INC-0048.

When a mention can't be resolved with enough confidence (below 0.75), or the resolver has to
guess, the item goes to `data/review_queue.jsonl` instead of the graph.

## 2. Serve

The browser posts the conversation to `/chat`. The agent (`api/agent.py`) streams a Claude
tool-use loop and emits SSE events:

| Event | Payload |
|---|---|
| `tool` | `{name, args}` for each tool call (the UI shows "Searching graph…" and a trace) |
| `token` | answer text, streamed |
| `graph` | `{nodes, edges}`: the subgraph of everything the tools touched (cap 150 nodes) |
| `citations` | the documents and rows the answer actually cites |
| `done` | `{tool_calls}` |

**Worked example: "What maintenance happened on AHU-3 in the 14 days before its last incident?"**
(question 7 of the Q&A eval, 9 s):

1. `find_entities("AHU-3")` → `AHU-03`.
2. `run_cypher`: last incident on AHU-03 → INC-0048, 2026-05-26 15:29, report DOC-IR-0048.
3. `run_cypher`: work orders on AHU-03 and its parts (`HAS_PART*0..2`) opened 2026-05-12 15:29 to
   2026-05-26 15:29 → WO-10214 (INSP), WO-10216 (PM on the OA temperature sensor).
4. `run_cypher`: `PRECEDED` edges into INC-0048, to cross-check.

The answer is a table of the two work orders with citations `[DOC-IR-0048] [WO-10214]
[WO-10216]`. It also notes that WO-10209 falls 14.4 days before the incident, so it is outside the
window. Clicking a citation opens the report at the cited chunk. Work orders open as their CSV row.
The graph pane shows the incident, the AHU, its parts and the work orders.

Every query runs in a READ transaction. `run_cypher` passes through the Cypher guard first: write
keywords are rejected, `LIMIT 200` is forced, and the timeout is 10 s.

## 3. Evaluate

- `make eval-extraction` compares the graph with `links.json`, relationship by relationship, and
  scores the extractor on 100 MaintIE gold texts.
- `make eval-qa` runs 30 questions built from the ground truth through `/chat`. An LLM judge
  scores each answer against the expected facts. A deterministic check confirms the expected
  documents were cited. `/stats` confirms that 0 write queries ran.

Results and the failure analysis are in [evaluation.md](evaluation.md).
