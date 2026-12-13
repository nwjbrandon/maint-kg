# Architecture

## Goal

Facilities teams keep the facts about one fault in four places: the asset register, the BMS alarm
log, the CMMS (work orders) and a folder of incident reports and SOPs. The pilot links them in one
graph so a question such as *"What maintenance happened on AHU-3 in the 14 days before its last
incident?"* or *"Which SOP applies to a supply-air temperature fault, and was it followed?"* is
answered from evidence, with citations, and with the subgraph shown.

## Scope

| In | Out (see [spec §13](spec.md#13-later-out-of-scope-for-the-pilot)) |
|---|---|
| AHUs and what they feed (VAVs, zones), their parts and points | Chillers/boilers beyond one node each as upstream equipment |
| Incidents, work orders, alarms, SOP versions | Live BMS alarm streaming |
| Synthetic documents with ground truth; open datasets | Real company documents (never sent to an API in this pilot) |
| Read-only chat + graph UI | Auth, roles, a reviewer UI, writes from the chat |

## Data flow

![Pipeline](diagrams/pipeline.svg)

```
LBNL Brick TTL + Brick.ttl ─► generate_site ─► site.json ─► brick_loader ───────────┐
LBNL fault inventory ─► lbnl_faults.json ─► generate_docs ─► MD/PDF + CSV + links.json│
                                                                                      ▼
CSV (WOs, alarms) ─► structured_loader ─────────────────────────────────────────► Neo4j
MD/PDF ─► parse ─► chunk ─► embed ─► extract (Claude) ─► resolve ─► link (rules) ──►  ▲
                                                                                      │
Browser ◄── SSE ── FastAPI /chat ── Claude tool loop ── 8 read-only tools ────────────┘
```

Ground truth (`data/ground_truth/links.json`) is read only by `eval/`.

## Stack

| Layer | Choice | Why |
|---|---|---|
| Graph | Neo4j 5 Community + APOC, in Docker | Native vector + full-text indexes, Cypher for the agent, a browser for debugging |
| Pipeline | Python 3.12 with uv, typer CLI | The ML stack (torch, sentence-transformers) has wheels for 3.12; system Python 3.15 does not |
| Embeddings | `BAAI/bge-small-en-v1.5` (384-d), local | Small, free, good enough for chunk retrieval and resolver candidates |
| LLM | Claude Sonnet 5.5 (Bedrock or Anthropic API) | Structured outputs for extraction; tool use for the agent |
| API | FastAPI + sse-starlette | Streaming tokens, tool status, graph and citations as separate events |
| UI | React 19 + Cytoscape.js (fCoSE) + Tailwind | Graph interaction (expand, filter, time slider) without a heavy framework |

## LLM providers

`kg/config.py` resolves `LLM_PROVIDER`:

| Value | Client | Model setting |
|---|---|---|
| `auto` (default) | Anthropic if `ANTHROPIC_API_KEY` is set, else Bedrock if boto3 finds AWS credentials, else offline | |
| `anthropic` | `anthropic.Anthropic` / `AsyncAnthropic` | `LLM_MODEL` (default `claude-sonnet-5-5`) |
| `bedrock` | `anthropic.AnthropicBedrock` / `AsyncAnthropicBedrock` (bedrock-runtime) | `BEDROCK_MODEL` (default `global.anthropic.claude-sonnet-5-5`), `AWS_REGION` |
| `offline` | none | Rule-based extraction and resolution; the chat lists retrieved evidence |

Extraction uses **structured outputs** (`output_config.format` with a strict JSON schema), not a
forced tool call: Sonnet 5.5 rejects forced `tool_choice`. Every call is cached on disk and its
tokens appended to `data/processed/llm_usage.jsonl`; `kg all` prints the totals per stage.

## Risks

| Risk | Mitigation in the pilot |
|---|---|
| Synthetic text is easier than real reports | Inconsistent naming, implied and unknown causes, PDFs, noise alarms on purpose; MaintIE as a real-text benchmark; plan to hand-label a real sample |
| Wrong links presented as fact | `provenance` + `confidence` on inferred edges; the agent must say "inferred"; low-confidence items go to the review queue |
| The agent writes to the DB | READ transactions everywhere + the Cypher guard; Q&A eval counts write queries (0) |
| Hallucinated citations | Only ids cited in the answer *and* present in tool results become citation events; the eval checks citations deterministically |
| LLM cost drift | Disk cache, per-stage token log, totals printed at the end of `kg all` |
