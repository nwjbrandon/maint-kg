# Decisions

Why the system is the way it is. Add a row whenever a choice changes how future work should be
done. Don't re-litigate these without a reason; if one changes, add a new row rather than
editing the old one.

## Architecture and stack

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | Neo4j 5 Community + APOC is the only store; every node also has `:Node` with a unique `id` | One store for graph, vectors and full text; a single constraint serves all id lookups |
| 2026-12-13 | Python 3.12 via uv (system Python is 3.15) | torch / sentence-transformers wheels |
| 2026-12-13 | torch pinned to the PyTorch CPU index on Linux | API image went from 7.1 GB to 3.7 GB; no GPU is used |
| 2026-12-13 | Local embeddings `BAAI/bge-small-en-v1.5` (384-d) | Free, fast, no data leaves the machine for retrieval |
| 2026-12-13 | Diagrams are SVGs from `docs/diagrams/gen_diagrams.py` (standard library only) | Render anywhere; no headless browser needed |
| 2026-12-13 | The built graph is committed as `db/neo4j.dump` | User's request; `make demo` works without downloading datasets or calling an LLM |

## Data

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | `data/raw/` and `data/cache/` are git-ignored; generated synthetic data, extractions, ground truth and eval results are committed | Raw files are large and some licences don't allow redistribution; derived files are needed to reproduce results |
| 2026-12-13 | ASRS from the public mirror `elihoole/asrs-aviation-reports` | `NASA-AIML/ASRS` is gated (HTTP 401). It is only used as a style reference |
| 2026-12-13 | LBNL DDAHU inventory PDF marked optional; the DDAHU template keeps its Brick model but no recorded faults | The link on LBNL's page returns 404 |
| 2026-12-13 | LBNL time-series ZIPs are opt-in (`--with-timeseries`) | ~600 MB and not used by the pilot; alarms are synthetic |
| 2026-12-13 | Fault table transcribed by hand, verified by evidence phrases against the PDF text | pypdf extracts the multi-line table cells out of order |
| 2026-12-13 | Generator seed 42; four asset reference styles; 36/15/9 stated/implied/unknown causes; a planted PM→incident pattern | Matches the spec's ratios and gives the temporal questions a real signal |

## LLM

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | Claude Sonnet 5.5 through Bedrock (`global.anthropic.claude-sonnet-5-5`, `ap-southeast-1`), with the Anthropic API as an alternative, chosen by `LLM_PROVIDER` | User's request: use the AWS credentials, keep an API-key option |
| 2026-12-13 | `AnthropicBedrock` (bedrock-runtime), not `AnthropicBedrockMantle` | Mantle returned 403 for this role |
| 2026-12-13 | Extraction uses structured outputs (`output_config.format`), not forced tool calls | Sonnet 5.5 rejects forced `tool_choice` with a 400 |
| 2026-12-13 | Every LLM step has a deterministic offline fallback | Tests, CI and a first look work without credentials |
| 2026-12-13 | Responses cached on disk by (content key, prompt version); tokens logged per stage | Re-runs are free; cost stays visible (spec §12) |
| 2026-12-13 | The extractor never sees equipment ids; failure modes and symptoms are enums | Ids come only from the resolver, so resolution can be measured on its own |
| 2026-12-13 | Extraction cache keyed on `content_key` (sha + PDF parser version for PDFs) | A parser fix must re-extract the affected PDFs without re-running every Markdown document |

## Graph and linking

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | Resolution cascade alias → fuzzy (same digits) → embedding → LLM adjudication, threshold 0.75; below goes to the review queue | Cheap and exact first; the LLM only picks among candidates |
| 2026-12-13 | Inferred edges carry `provenance`, `confidence`, `rule` and evidence; stated ones carry the evidence sentence and prompt version | Spec: every fact traceable; the agent must say stated vs inferred |
| 2026-12-13 | Linker windows: alarms 2 h, resolving CM 48 h, preceding WO 30 days (tools filter further, e.g. 14 days) | Wide enough to keep the edge; questions narrow it |
| 2026-12-13 | Each stage deletes and rewrites the edges it owns | Idempotence: re-running creates 0 nodes and no duplicate edges |

## Chat

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | Seven purpose-built tools + guarded `run_cypher` as a fallback | Common questions get reliable answers; the fallback covers the rest |
| 2026-12-13 | Read-only by construction: READ transactions + keyword guard + forced LIMIT + 10 s timeout | Spec: the chatbot must not write; two independent layers |
| 2026-12-13 | Citation events contain only ids both cited in the answer and present in tool results | Prevents citing documents the agent never saw |
| 2026-12-13 | Incident tools return the report id (`incident_doc`) | Without it the agent couldn't cite incident reports (Q16, Q17) |

## Process

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | Docs follow the `kaqg-learner` layout (README, `docs/roadmap.md` handoff, decisions, changelog) | User's request |
| 2026-12-13 | Push to both `nwjbrandon/maint-kg` and `Sygan-Engineering-Solutions/maint-kg` | User's request |
| 2026-12-13 | The original spec is kept as `docs/spec.md`; `PROGRESS.md` stays as the milestone log the spec asked for | The README now describes what was built |
