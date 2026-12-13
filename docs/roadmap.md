# Roadmap and Handoff

**Read this first if you're picking up the project, human or agent.** It covers what exists, how
to get it running, the rules of the codebase, and what to build next.

Related: [architecture.md](architecture.md) (design, stack, risks), [decisions.md](decisions.md)
(why things are the way they are), [changelog.md](changelog.md) (what changed each session),
[spec.md](spec.md) (the original build spec), [PROGRESS.md](../PROGRESS.md) (the milestone log the spec asked for).
At the end of every work session: update §1 and §6 here, add a row to the changelog, and add a
decision row for any choice that affects future work.

*Last updated: 2026-12-13. Milestones M1–M9 done.*

---

## 1. Snapshot

| | |
|---|---|
| **Goal** | Link assets, incident reports, work orders and SOPs for a building's AHUs in a knowledge graph; answer questions about them in a chatbot with citations and the subgraph shown next to the answer |
| **Data** | Real open data (LBNL FDD Brick models + fault inventory, Brick 1.5.0, MaintIE) + a synthetic site "Terminal X" with documents generated from the LBNL fault list and a ground-truth link file |
| **Graph (Neo4j)** | 1,635 nodes, 3,054 relationships: 1 site, 3 levels, 12 zones, 36 spaces, 86 equipment (6 AHU, 24 VAV), 254 points, 60 incidents, 282 work orders, 500 alarms, 14 SOP versions / 92 steps, 7 failure modes, 10 symptoms, 74 documents / 199 chunks |
| **LLM** | Claude Sonnet 5.5 via Amazon Bedrock (`global.anthropic.claude-sonnet-5-5`, `ap-southeast-1`) or the Anthropic API; offline rule-based fallback for every step. Logged spend so far: ≈230k input / 61k output tokens (`data/processed/llm_usage.jsonl`; the chat agent's own calls are not logged) |
| **Quality** | Asset resolution F1 0.992; stated root cause F1 1.000; inferred root cause F1 0.857; RESOLVED_BY 1.000; Q&A 29/30 with 100% citation accuracy and 0 write queries ([evaluation.md](evaluation.md)) |
| **Tests** | 42 pytest tests (`make test`); frontend type-checks (`make typecheck`) |
| **Next** | Real data, review-queue UI (§6) |

## 2. Get it running

```bash
cp .env.example .env                # LLM_PROVIDER=auto: Anthropic key → Bedrock (boto3 creds) → offline
make demo                           # restore db/neo4j.dump, start Neo4j :7474/:7687, API :8000, web :5173
curl localhost:8000/health          # {"status":"ok","neo4j":true,"llm":"bedrock:global.anthropic.claude-sonnet-5-5"}
make test
```

- **From scratch:** `make install && make neo4j && make schema && make data && make generate && make kg`.
  `make kg` is idempotent: it prints the node delta (0 on a re-run) and the token totals per stage.
- **LLM cache:** responses are cached in `data/cache/llm/<stage>/<sha>.json` keyed on the document's
  content key and the prompt version, so re-runs are free. The cache is git-ignored; a fresh clone
  re-extracts once (~60 calls).
- **Local dev without Docker for the API/web:** `make neo4j`, then `make api` and `make web`
  (Vite proxies `/api` to :8000).
- After changing the graph, run `make dump` and commit `db/neo4j.dump`.

## 3. Codebase map

| Path | What it does |
|---|---|
| `kg/cli.py` | `kg schema / load-brick / load-structured / parse / extract / resolve / link / all / stats / reset` |
| `kg/config.py` | Paths, `.env`, provider resolution (`provider()`, `model_id()`, `llm_label()`), thresholds |
| `kg/db.py` | Neo4j driver; `run` (write), `read` / `read_raw` (READ transactions), batching, schema |
| `kg/llm.py` | Anthropic / Bedrock client, versioned prompt loading, structured outputs with a disk cache, token log |
| `kg/schema.cypher` | Uniqueness constraints, property indexes, full-text and vector indexes |
| `kg/brick_loader.py` | Brick.ttl class hierarchy → labels; site backbone from `site.json`; FailureMode + Symptom vocab; alias table |
| `kg/structured_loader.py` | Vendors/teams, work orders and alarms from CSV (with `source` / `source_row`) |
| `kg/parse.py` | Markdown / PDF → sections → chunks (40–800 tokens) → embeddings; skip unchanged files |
| `kg/extract.py`, `kg/extract_rules.py` | LLM extraction (incidents, SOPs, WO texts) with spans; offline rules |
| `kg/resolve.py` | Entity resolution cascade (alias → fuzzy → embedding → LLM adjudication); writes extraction edges and the review queue |
| `kg/link.py` | Temporal rules: TRIGGERED_BY, inferred ROOT_CAUSE, inferred RESOLVED_BY, SHOULD_FOLLOW, PRECEDED |
| `kg/vocab.py` | Symptom taxonomy and alarm signatures per failure mode |
| `kg/prompts/*.md` | Versioned prompts (front matter `version:`) |
| `api/main.py` | FastAPI: `/chat` (SSE), `/node/{id}`, `/document/{id}`, `/explore`, `/stats`, `/health` |
| `api/agent.py` | Streaming tool-use loop (max 8 tool calls per turn), graph + citation events, offline fallback |
| `api/tools.py` | The 8 tools and the node/edge serialisers used by the UI |
| `api/cypher_guard.py` | Read-only guard for `run_cypher` |
| `api/prompts/system.md` | Agent rules, schema, few-shot Cypher |
| `scripts/` | `download_data.py`, `build_lbnl_faults.py`, `generate_site.py`, `generate_docs.py` |
| `eval/` | `build_questions.py`, `extraction_eval.py`, `qa_eval.py`, `report.md`, `results/` |
| `web/src/` | `App.tsx`, `api.ts`, `components/` (ChatPane, GraphPane, Inspector, DocumentViewer, Legend) |
| `docs/diagrams/gen_diagrams.py` | SVG generator (`make diagrams`) |

## 4. Rules of the codebase

1. **No real company documents go to any API.** Only the open and synthetic data in this repo.
2. **Raw downloads stay out of git** (`data/raw/`, re-created by `make data`). Commit only derived
   and synthetic files, and only data whose licence allows it.
3. **Every graph fact is traceable** to a `Chunk` (`MENTIONED_IN` with spans) or a structured source
   row (`source`, `source_row` on work orders and alarms). Inferred edges carry
   `provenance: 'inferred'`, a confidence and their evidence.
4. **The chatbot is read-only.** Tools use READ transactions; `run_cypher` goes through the guard.
   Neo4j itself refuses writes in a READ transaction, so the guard is the second line, not the only one.
5. **Prompts are files with a version**, and the prompt version is stored on each extracted fact.
   Change a prompt → bump its `version:` → `make kg` re-extracts only what that prompt touches.
6. **The pipeline is idempotent.** Re-running `kg all` must create 0 new nodes. Every stage deletes
   and rewrites the edges it owns.
7. **Ground truth is for evals only.** Nothing in `kg/` or `api/` reads `data/ground_truth/`.
8. **Every LLM step has an offline fallback** so the pipeline and tests run without credentials.
9. **Secrets:** `.env` is git-ignored; AWS credentials come from the boto3 chain only. Never commit keys.
10. Ask the user before committing or pushing. The repo is pushed to both
    `nwjbrandon/maint-kg` and `Sygan-Engineering-Solutions/maint-kg`.

## 5. Milestone history

| # | Milestone | Done when (spec) | Outcome |
|---|---|---|---|
| M1 | Scaffold, Docker Neo4j, schema | `kg schema` applies constraints and vector index | ✅ 23 statements; APOC 5.26 |
| M2 | Data download | datasets 1–4 fetched, `lbnl_faults.json` exists | ✅ 11/12 files; LBNL DDAHU PDF is a dead link (404); ASRS from a public mirror. 7 failure modes verified against the PDF text |
| M3 | Synthetic site and documents | docs + `links.json`; naming and causes as specified | ✅ 60 incidents (36 stated / 15 implied / 9 unknown causes; 15 PDFs), 14 SOP versions, 282 WOs, 500 alarms; leak audit clean |
| M4 | Backbone and structured load | Site→Level→Zone, 6 AHUs with parts/points, WOs linked | ✅ |
| M5 | Parse, extract, resolve, link | `kg all` end to end; re-run creates 0 nodes; review queue | ✅ 0 new nodes on re-run; 74 review items |
| M6 | Extraction eval | per-relationship scores in `eval/report.md` | ✅ |
| M7 | Chat API | §1 example questions answered with citations over SSE; guard tests pass | ✅ |
| M8 | Web UI | chat, graph, citations open documents, node expansion | ✅ checked with Playwright screenshots, 0 console errors |
| M9 | Q&A eval | report generated, failures analysed | ✅ 29/30; analysis in [evaluation.md](evaluation.md) |

## 6. What's left

| Item | Notes |
|---|---|
| Real data | Swap the synthetic docs for a real CMMS export, incident reports and SOP library. Asset ids should come from the asset register / BIM (IFC `GlobalId`); extend the alias table from it. Re-run both evals on a hand-labelled sample |
| Review-queue UI | `data/review_queue.jsonl` (74 items: low-confidence asset mentions and symptoms) has no UI; accepted items should become alias-table entries |
| Unresolved incidents in aggregations | Q21 fails because INC-0060 has no AFFECTED edge, so its preceding PM is not linked; either show "unlinked incidents" in tool output or let the linker fall back to the location |
| Confidence calibration | The extractor's self-reported confidence is not calibrated; one stated cause at 0.7 fell under the threshold in an earlier run ([evaluation.md](evaluation.md#failure-analysis)) |
| Time series | LBNL time-series ZIPs (SDAHU ≈ 600 MB) are opt-in (`download_data.py --with-timeseries`) and not used; alarms are synthetic |
| Auth, live BMS alarms | Out of scope for the pilot ([spec §13](spec.md#13-later-out-of-scope-for-the-pilot)) |

## 7. Known gaps

- Scores are on synthetic text written from templates + Claude; real reports are messier.
- The chat agent's LLM calls are not in the token log (only pipeline and eval stages are).
- `docling` is an optional extra; the default PDF path is pypdf, which needs `unwrap_bullets` to
  re-join wrapped list items.
- The LBNL dual-duct (DDAHU) inventory PDF returns 404, so DDAHU has a Brick model but no recorded
  faults; AHU-02 and AHU-05 use the DDAHU template and draw faults from the shared failure-mode list.
