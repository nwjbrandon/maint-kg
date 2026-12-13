# PROGRESS

The milestone log the [spec](docs/spec.md) asked for: what was done, decisions, and what could not
be done. Current state and next steps are in [docs/roadmap.md](docs/roadmap.md); the decision log
is [docs/decisions.md](docs/decisions.md).

## M1: Scaffold, Docker Neo4j, schema ✅

- `docker-compose.yml`: Neo4j 5 Community + APOC (7474/7687), API (8000), web (5173).
- `kg schema` applies 23 statements: uniqueness constraints per label plus `:Node`, property
  indexes on `Incident.ts`, `WorkOrder.opened` and `Alarm.ts`, the full-text index `chunk_text`, and
  the vector index `chunk_embedding` (384-d, cosine).
- Python 3.12 through uv; the system Python 3.15 has no torch wheels.

## M2: Data download ✅ (11/12 files)

- `scripts/download_data.py` is idempotent and size-checked, and writes `data/raw/manifest.json`.
- **Changed URLs and fallbacks:**
  - `NASA-AIML/ASRS` is gated (HTTP 401). The public mirror `elihoole/asrs-aviation-reports`
    (test split) is used instead, only as a style reference.
  - The **LBNL DDAHU inventory PDF** linked from https://faultdetection.lbl.gov/data returns 404.
    It is marked optional, and DDAHU keeps its Brick model with no recorded faults.
  - The figshare `LBNLDataSynthesisInventory.pdf` supplied the MZVAV/SZVAV fault entries.
- LBNL time-series ZIPs (SDAHU ≈ 600 MB) and the optional Zenodo logbook are opt-in
  (`--with-timeseries`, `--optional`). The pilot doesn't need them.
- `data/processed/lbnl_faults.json` covers 5 datasets with 14 fault entries, mapped to 7 failure
  modes. The PDF tables extract out of order, so they were transcribed by hand. Every entry's
  evidence phrase is verified against the PDF text by `scripts/build_lbnl_faults.py`.

## M3: Synthetic site and documents ✅

- `generate_site.py --seed 42` builds Terminal X:
  - 3 levels, 12 zones, 36 spaces;
  - 6 AHUs (AHU-02 and AHU-05 on the DDAHU template, the rest SDAHU), 24 VAVs, CH-01, BLR-01;
  - 86 equipment and 254 points;
  - 3 vendors and 2 teams; 24 months.
- `generate_docs.py --seed 42 --llm` produces:
  - 60 incidents: 36 stated, 15 implied and 9 unknown causes; 15 rendered to PDF;
  - asset references: 23 registered, 26 descriptive, 8 unregistered, 3 ambiguous;
  - 14 SOP versions (4 with a v2), 282 work orders, 500 alarms, and `links.json`.
- Spot check of 5 incidents: naming and cause disclosure as specified.
- Leak audit: 0 INC-, FM- or SOP ids, and 0 unexpected unit ids, in the narratives.
- **Bug found and fixed:** the step index each v2 SOP skips was off by one for SOP-103, 105 and
  107, because v2 dropped a step. Regenerated, and only 27 documents changed.

## M4: Backbone and structured load ✅

The graph has Site → Level → Zone → Space, 6 AHUs with parts and points from the LBNL Brick
models, and all 282 work orders linked to equipment and a vendor or team. The SDAHU return fan
first lost its points: both fans are `brick:Fan`, so names containing "return" now map to RF.

## M5: Parse, extract, resolve, link ✅

- `kg all` runs end to end. A re-run gives `nodes 1635 -> 1635 (+0)` and 0 new LLM calls, because
  responses are cached.
- Resolution: AFFECTED for 59/60 incidents, by method llm 69, alias 43, fuzzy 2. The review queue
  holds 74 items (54 asset mentions, 20 symptoms).
- Link: TRIGGERED_BY 93; inferred ROOT_CAUSE 18; RESOLVED_BY 27 stated + 31 inferred;
  SHOULD_FOLLOW 54; PRECEDED 145.
- **LLM decision:** Sonnet 5.5 on Bedrock rejects forced `tool_choice` (400), so extraction uses
  structured outputs (`output_config.format`). `AnthropicBedrockMantle` returned 403, so the
  bedrock-runtime client is used. The Anthropic API works the same way through
  `LLM_PROVIDER=anthropic` / `ANTHROPIC_API_KEY`.
- **Token usage** is logged in `data/processed/llm_usage.jsonl` and printed by `kg all`. Logged so
  far (non-cached): about 230k input and 61k output tokens over 170 calls:

  | Stage | Calls |
  |---|---:|
  | extract | 42 |
  | resolve | 48 |
  | MaintIE | 5 |
  | judge | 66 |
  | generate | 9 |

  Earlier runs from before the log was reset aren't included, and neither are the chat agent's
  calls.

## M6: Extraction eval ✅

`eval/report.md`:
- AFFECTED F1 0.992;
- stated ROOT_CAUSE 1.000, inferred 0.857;
- RESOLVED_BY 1.000; SHOULD_FOLLOW 0.947; HAS_SYMPTOM 0.947; PERFORMED_ON 1.000;
- MaintIE exact-span F1 0.724, overlap 0.985.

**Caveat:** synthetic text, so treat these scores as an upper bound.

## M7: Chat API ✅

- Both §1 example questions return cited answers over `curl` SSE.
- The Cypher guard tests pass, and Neo4j itself refuses writes in a READ transaction (tested).

## M8: Web UI ✅

- `docker compose up` gives working chat, graph, citations and node expansion.
- Checked with Playwright screenshots (`docs/images/`), with 0 console errors.
- That check found and fixed:
  1. **No edges in the graph.** A relationship returned on its own carries endpoint nodes without
     properties, so `source`/`target` were null. Endpoint ids are now returned explicitly.
  2. **The agent couldn't cite incident reports** from SOP-compliance answers. The incident tools
     now return `incident_doc`, and the system prompt maps INC-NNNN → DOC-IR-NNNN.
  3. **An action cut off mid-sentence** in a PDF report (INC-0058): the PDF text layer wraps
     bullets. Fixed with `unwrap_bullets`. A parser version and a `content_key` now force re-parsing
     and re-extraction of only the affected PDFs (15 LLM calls); extraction scores are unchanged.
  4. Explore now defaults to the fCoSE layout. The hierarchy layout put 72 components on one row.

## M9: Q&A eval ✅

- 30 questions built from the ground truth. Latest run: **29/30 (96.7%)**, citation accuracy
  **100%**, **0 write queries** (30 Cypher queries executed, 0 rejected).
- Failure analysis:
  - **Q21 (aggregation, still failing):** the answer counts 10 incidents for Coolair instead of 11.
    INC-0060 names only "one of the level 2 air handlers", so it has no AFFECTED edge, and
    Coolair's PM WO-10277 gets no PRECEDED edge to it. The answer matches the graph; the graph is
    missing one link. Proposed fixes are in the roadmap.
  - **Q16 and Q17 (earlier run):** correct answers but missing the incident-report citation.
    Fixed in M8 item 2; citation accuracy went from 93.3% to 100%.
  - **Q9 (first run):** INC-0057's stated cause was extracted at confidence 0.7, below the 0.75
    threshold. It went to the review queue and was then inferred from alarms, so the answer said
    "inferred". It passed after regeneration, but the extractor's confidence is not calibrated
    (open item).

Full details: [docs/evaluation.md](docs/evaluation.md).

## Not done / out of scope

- Real company data (spec §12: never sent to an API in this pilot).
- A reviewer UI for `review_queue.jsonl`, live BMS alarms, auth (spec §13).
- LBNL time series (opt-in download, unused).


## Web (M8): build notes

Built the frontend in `web/` (Vite 8 + React 19 + TypeScript 7, Tailwind v4 via `@tailwindcss/vite` + typography plugin, Cytoscape.js via `react-cytoscapejs` + `cytoscape-fcose`, `react-markdown` + `remark-gfm`).

- `src/api.ts`: types, JSON fetchers (`/node/{id}` and `/document/{id}` ids are `encodeURIComponent`-ed), incremental SSE parser (fetch + ReadableStream; CRLF, multi-line `data:`, comments, split chunks), `streamChat`, `mergeGraphs`, `eventTime`.
- `ChatPane`: streaming Markdown answers, `[DOC-ID]` / `[A, B]` citations turned into chips that open the document viewer at the cited chunk, a Sources list, live "Searching graph…: <tool>" status, collapsible "How I found this" tool trace, 6 example chips, Stop / New conversation. `session_id` is kept in sessionStorage.
- `GraphPane`: nodes coloured by label, legend (click to hide a type, checkbox to toggle its text labels), edge labels (PRECEDED shows `gap_days`), dashed inferred ROOT_CAUSE, Fit / Re-layout / layout picker / edge-label toggle, dual-thumb date slider over Incident/WorkOrder/Alarm, click selects, double-click expands via `/node/{id}` and merges.
- `Inspector` (collapsible): properties, linked documents, 1-hop neighbours, "Expand neighbours", embedded `DocumentViewer` (chunks as `#chunk-<id>`, scroll + highlight).
- Explore tab loads `/explore` lazily into a second graph (default layout fCoSE; "Hierarchy" = breadthfirst rooted at Site nodes is in the picker). Header has a `/health` badge; footer shows `/stats`.
- Dev: `cd web && npm install && npm run dev` (proxies `/api` to `http://localhost:8000`, prefix stripped; override with `VITE_API_TARGET`). Prod: `web/Dockerfile` (node:24-alpine build → nginx:alpine) + `web/nginx.conf` (`/api/` → `http://api:8000/`, `proxy_buffering off`, 1 h read timeout).
- Verified: `npx tsc --noEmit` and `npm run build` pass; then tested against the live Docker stack with Playwright (see M8 below).
