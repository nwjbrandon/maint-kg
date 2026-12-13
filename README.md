# Facilities Knowledge Graph + Chatbot (AHU pilot)

A knowledge graph that links **assets, incident reports, maintenance work orders and SOPs** for a
building's air-handling units, and a browser app where you ask questions in a chatbot, get
**grounded answers with citations**, and see the **subgraph behind the answer** next to the chat.

No public dataset links incidents, work orders and SOPs for the same assets, so the pilot is built
from **real open asset and fault data** (LBNL fault-detection datasets + the Brick ontology) plus
**synthetic documents generated with known ground truth**. That lets us measure extraction and Q&A
accuracy before pointing the pipeline at real company data.

| Chat | Explore |
|---|---|
| ![Chat with a cited answer and the subgraph behind it](docs/images/chat.png) | ![The site, levels, zones and equipment](docs/images/explore.png) |

## Status

| | |
|---|---|
| ✅ **Working now** | All nine milestones of the [spec](docs/spec.md): Neo4j graph of 1,635 nodes / 3,054 relationships (6 AHUs, 86 equipment, 254 points, 60 incidents, 282 work orders, 500 alarms, 14 SOP versions) · 6-stage `kg` pipeline, idempotent, with Claude Sonnet 5.5 extraction and an offline rule-based fallback · read-only chat agent with 8 graph tools, SSE streaming and citations · React + Cytoscape UI · evals: asset resolution F1 0.99, stated root cause F1 1.00, Q&A 29/30 with 0 write queries |
| 🔜 **Next** | Point it at a real CMMS export, incident reports and SOP library; a reviewer UI for the review queue ([roadmap §6](docs/roadmap.md#6-whats-left)) |

The scores are on **synthetic** documents whose style we control; expect lower numbers on real
reports. See [evaluation](docs/evaluation.md) for the failure analysis.

## Documentation

| Doc | What's in it |
|---|---|
| [**Roadmap and handoff**](docs/roadmap.md) | **Start here to continue the work:** current state, setup, codebase map, rules, milestone history, what's left, known gaps |
| [How it works](docs/how-it-works.md) | Build → serve → evaluate, with a worked example from a question to a cited answer |
| [Knowledge graph](docs/knowledge-graph.md) | Node and relationship types, provenance, indexes, example Cypher, dump/restore |
| [Data ingest](docs/data-ingest.md) | The datasets, the synthetic generator, and each pipeline stage (parse → extract → resolve → link) |
| [API](docs/api.md) | `/chat` SSE events, the 8 agent tools, the Cypher guard, other endpoints |
| [Frontend](docs/frontend.md) | Chat, graph, inspector and document viewer; code map |
| [Evaluation](docs/evaluation.md) · [latest report](eval/report.md) | How extraction and Q&A are scored, results, failure analysis |
| [Architecture](docs/architecture.md) | Goal, scope, stack, data flow, LLM providers, risks |
| [Testing](docs/testing.md) | Unit tests, acceptance checks, what to run after a change |
| [Decisions](docs/decisions.md) · [Changelog](docs/changelog.md) | Why things are the way they are; what changed each session |
| [Original spec](docs/spec.md) · [PROGRESS.md](PROGRESS.md) | The build spec as given; the milestone log it asked for |

## Architecture

![Pipeline](docs/diagrams/pipeline.svg)

| Layer | Tech |
|---|---|
| Graph store | **Neo4j 5** Community + APOC; vector index (384-d, cosine) and full-text index on chunks |
| Ingestion | **Python 3.12** (uv), `kg` CLI (typer): rdflib for Brick, pypdf (docling optional), sentence-transformers `BAAI/bge-small-en-v1.5`, rapidfuzz |
| LLM | **Claude Sonnet 5.5** through **Amazon Bedrock** (`global.anthropic.claude-sonnet-5-5`) or the **Anthropic API** (`claude-sonnet-5-5`); structured outputs for extraction; every LLM step has a deterministic offline fallback |
| Chat backend | FastAPI + sse-starlette; Claude tool-use loop over 8 read-only graph tools |
| Frontend | Vite 8, React 19, TypeScript 7, Tailwind 4, Cytoscape.js (fCoSE) |

## Quick start

Requirements: Docker. For local development also [uv](https://docs.astral.sh/uv/) and Node 20+.

```bash
cp .env.example .env     # pick an LLM provider (below); the graph works without one
make demo                # restore db/neo4j.dump into Neo4j, then start Neo4j + API + web
```

Open **http://localhost:5173**. Neo4j Browser is at http://localhost:7474 (`neo4j` / `maintkg-pilot`).

**LLM provider.** `LLM_PROVIDER=auto` (the default) picks the first that works:

| Provider | Set in `.env` | Notes |
|---|---|---|
| Anthropic API | `ANTHROPIC_API_KEY=…` (`LLM_MODEL`, default `claude-sonnet-5-5`) | |
| Amazon Bedrock | AWS credentials in the usual boto3 chain; `AWS_REGION`, `BEDROCK_MODEL` | Docker mounts `~/.aws` read-only into the API container |
| Offline | `LLM_PROVIDER=offline` or `KG_OFFLINE=1` | Rule-based extraction; the chat retrieves and lists evidence instead of writing an answer |

**Rebuild everything from scratch** instead of restoring the dump:

```bash
make install             # uv sync + npm install
make neo4j && make schema
make data                # download the open datasets into data/raw/ (git-ignored)
make generate            # synthetic site, documents and ground truth (seed 42)
make kg                  # parse → extract → resolve → link; prints node delta and token totals
make up                  # API :8000 + web :5173 in Docker
```

The generated documents, extractions and ground truth are committed, and LLM responses are cached
under `data/cache/` (git-ignored), so `make kg` on a fresh clone calls the LLM once per document.

### Useful commands

| Command | Does |
|---|---|
| `make test` | Unit tests: Cypher guard, chunker, resolver, linker rules (42) |
| `make typecheck` | Frontend type check |
| `make kg` | Whole ingestion pipeline; re-running creates 0 new nodes. Stages: `uv run kg schema / load-brick / load-structured / parse / extract / resolve / link` |
| `make eval-extraction` | Per-relationship P/R/F1 against the ground truth + MaintIE → [eval/report.md](eval/report.md) |
| `make eval-qa` | 30 questions through `/chat`, LLM judge + citation check → [eval/report.md](eval/report.md) |
| `make dump` / `make restore` | Offline dump of the graph to `db/neo4j.dump` (committed) / load it back |
| `make api` / `make web` | Local dev servers with reload (API :8000, Vite :5173 proxying `/api`) |
| `make diagrams` | Regenerate the SVG diagrams in `docs/diagrams/` |
| `uv run kg stats` | Node and relationship counts |

## Repository layout

```
kg/                 ingestion package and `kg` CLI: Brick + CSV loaders, parse, extract, resolve, link
kg/prompts/         versioned prompts (the version is stored on every extracted fact)
api/                FastAPI app, agent loop, 8 graph tools, Cypher guard, system prompt
web/                React + Cytoscape UI (Dockerfile builds to nginx)
scripts/            dataset download, LBNL fault table, synthetic site + document generators
data/generated/     synthetic incident reports (MD + PDF), SOPs, work orders, alarms, vendors
data/ground_truth/  links.json: every true relationship, used only by the evals
data/processed/     LBNL fault list, alias table, extractions, LLM token log
eval/               question builder, extraction and Q&A evals, results, report.md
db/neo4j.dump       the built graph (make restore)
docs/               documentation, diagrams + generator, screenshots, original spec
tests/              pytest
```

## Data notice

Only open and synthetic data is used; no real company documents are sent to any API.

- **LBNL Fault Detection and Diagnostics Datasets** (CC-BY): Brick models and the fault
  inventory are the causal source for the synthetic faults. Raw files are not committed;
  `make data` downloads them.
- **Brick Schema** v1.5.0 (BSD): class hierarchy and relationship vocabulary.
- **MaintIE** (MIT): gold-annotated maintenance texts, used as an extraction benchmark and a
  style reference for work orders.
- **NASA ASRS** narratives (public; the `elihoole/asrs-aviation-reports` mirror): style reference
  for incident reports only.
- Everything under `data/generated/` (site, people, vendors, incidents, SOPs, work orders, alarms)
  is fictional.
