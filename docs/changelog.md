# Changelog

One row per work session: what changed and anything the next session should know. Newest last.

| Date | Area | Done | Notes |
|---|---|---|---|
| 2026-12-13 | M1–M5 | Scaffold, Docker Neo4j, schema; dataset download (11/12 files); LBNL fault table; synthetic site, documents and ground truth; Brick + CSV loaders; parse, extract, resolve, link; `kg all` idempotent | Bedrock Sonnet 5.5 chosen after forced `tool_choice` returned 400 → structured outputs; Anthropic API kept as an option |
| 2026-12-13 | M6–M7 | Extraction eval + MaintIE; chat API with 8 tools, Cypher guard, SSE | SOP v2 step indices off by one in the generator → fixed and regenerated |
| 2026-12-13 | M8–M9 | React + Cytoscape UI; Docker stack; Q&A eval (29/30) | CPU-only torch for the API image; removed `AWS_PROFILE=""` from compose (it broke boto3) |
| 2026-12-13 | Fixes after the UI check | Graph edges had null endpoints (a relationship returned alone has no endpoint properties) → endpoint ids passed explicitly; incident tools return the report id → citation accuracy 100%; PDF bullet unwrapping + parser/content keys; Explore defaults to fCoSE | Re-run: extraction scores unchanged; Q&A 29/30 |
| 2026-12-13 | Docs + repo | README and `docs/` in the kaqg-learner style; spec moved to `docs/spec.md`; screenshots; `db/neo4j.dump`; pushed to both GitHub repos | |
