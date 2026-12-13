# Knowledge graph

![Graph model](diagrams/graph-model.svg)

Every node has a unique `id` and the extra label `:Node` (one uniqueness constraint covers all
lookups). Equipment nodes also carry a sub-label from the Brick class hierarchy (`AHU`, `VAV`,
`Fan`, `Coil`, `Damper`, `Filter`, `Sensor`).

## Nodes

| Label | Count | Key properties | Example id | Comes from |
|---|---:|---|---|---|
| Site / Level / Zone / Space | 1 / 3 / 12 / 36 | `name` | `ZONE-L2-E` | `site.json` |
| Equipment (+ sub-label) | 86 | `name`, `brick_class`, `aliases`, `template` (AHUs: SDAHU/DDAHU) | `AHU-03`, `AHU-03-CC`, `VAV-03-2`, `CH-01` | `site.json`, Brick |
| Point | 254 | `brick_class`, `unit` | `AHU-03-CC.CHWC_VLV` | LBNL Brick models |
| Incident | 60 | `ts`, `severity`, `title`, `summary`, `location_text`, `actions[]`, `doc_id`, `text_cause_hint`, `extractor`, `prompt_version` | `INC-0042` (report `DOC-IR-0042`) | extraction |
| WorkOrder | 282 | `type` (PM/CM/INSP), `opened`, `closed`, `text`, `actions[]`, `component`, `fm_hint`, `source`, `source_row` | `WO-10234` | `work_orders.csv` + WO text extraction |
| Alarm | 500 | `ts`, `kind`, `priority`, `point_id`, `source`, `source_row` | `ALM-00012` | `alarms.csv` |
| SOP / SOPStep | 14 / 92 | `family`, `version`, `effective_from`, `effective_to`, `doc_id` / `n`, `text` | `SOP-103-v2`, `SOP-103-v2-s4` | extraction |
| FailureMode | 7 | `name`, `component_class`, `alarm_component_class`, `alarm_kind` | `FM-SAT-BIAS` | LBNL fault list |
| Symptom | 10 | `name` | `SYM-ZONE-HOT` | `kg/vocab.py` |
| Vendor / Team | 3 / 2 | `name` | `VEN-02`, `TEAM-NIGHT` | `vendors.csv` |
| Document / Chunk | 74 / 199 | `type`, `title`, `path`, `sha256`, `content_key` / `text`, `section`, `page`, `embedding` | `DOC-IR-0042`, `DOC-IR-0042#c1` | parse |

## Relationships

| Relationship | Count | Set by | Provenance |
|---|---:|---|---|
| `(Level)-[:PART_OF]->(Site)`, `(Zone)-[:PART_OF]->(Level)`, `(Space)-[:PART_OF]->(Zone)`, `(Chunk)-[:PART_OF]->(Document)` | 250 | loaders, parse | structural |
| `(Equipment)-[:HAS_PART]->(Equipment)` | 54 | brick_loader | Brick model |
| `(Equipment)-[:HAS_POINT]->(Point)` | 254 | brick_loader | Brick model |
| `(Equipment)-[:FEEDS]->(Equipment\|Zone)` | 60 | brick_loader | AHU → VAV → Zone, CH-01 → coils, BLR-01 → coils |
| `(Equipment)-[:LOCATED_IN]->(Level\|Zone)` | 86 | brick_loader | |
| `(WorkOrder)-[:PERFORMED_ON]->(Equipment)`, `-[:PERFORMED_BY]->(Vendor\|Team)` | 282 / 282 | structured_loader | CSV row |
| `(Alarm)-[:ON_POINT]->(Point)` | 500 | structured_loader | CSV row |
| `(Incident)-[:AFFECTED]->(Equipment)` | 59 | resolve | extraction + resolver `method`, `confidence` |
| `(Incident)-[:OCCURRED_IN]->(Zone\|Level)` | 60 | resolve | location text |
| `(Incident)-[:HAS_SYMPTOM]->(Symptom)` | 151 | resolve | extraction |
| `(Incident)-[:ROOT_CAUSE]->(FailureMode)` | 54 | resolve (stated) / link (inferred) | `provenance: 'stated'\|'inferred'`, `confidence`; inferred also `rule`, `evidence_alarms` |
| `(Incident)-[:RESOLVED_BY]->(WorkOrder)` | 58 | resolve (WO cited in text) / link (first CM within 48 h) | `provenance` |
| `(Incident)-[:SHOULD_FOLLOW]->(SOP)` | 54 | link | SOP version in force at `ts` for the incident's cause |
| `(Incident)-[:TRIGGERED_BY]->(Alarm)` | 93 | link | alarms on the AHU, its parts or VAVs within 2 h before |
| `(WorkOrder)-[:PRECEDED {gap_days, relation}]->(Incident)` | 145 | link | WO within 30 days before, on the same equipment, a part, or upstream (`relation`) |
| `(SOP)-[:HAS_STEP]->(SOPStep)`, `-[:SUPERSEDES]->(SOP)`, `-[:APPLIES_TO]->(FailureMode)` | 92 / 4 / 11 | resolve | extraction |
| `(any)-[:MENTIONED_IN {span_start, span_end}]->(Chunk)` | 505 | resolve | the evidence for each extracted fact; asset mentions also carry `confidence`, `method`, `prompt_version` |

**Traceability rule:** every fact comes from a chunk (`MENTIONED_IN` with a span) or a structured
row (`source`, `source_row`). Inferred edges carry `provenance: 'inferred'`, a confidence and the
evidence that produced them, so the agent and the UI can show them differently (dashed in the graph).

## Indexes

From `kg/schema.cypher` (applied by `kg schema` and on API start):

- a uniqueness constraint on `id` for `:Node` and each main label;
- property indexes on `Incident.ts`, `WorkOrder.opened`, `Alarm.ts`;
- full-text index `chunk_text` on `Chunk.text`;
- vector index `chunk_embedding` on `Chunk.embedding` (384 dimensions, cosine).

## Example Cypher

```cypher
// Work orders on AHU-03 and its parts in the 14 days before its last incident
MATCH (i:Incident)-[:AFFECTED]->(a:AHU {id:'AHU-03'}) WITH a, i ORDER BY i.ts DESC LIMIT 1
MATCH (a)-[:HAS_PART*0..2]->(e)<-[:PERFORMED_ON]-(w:WorkOrder)
WHERE datetime(w.opened) >= datetime(i.ts) - duration('P14D') AND datetime(w.opened) < datetime(i.ts)
RETURN i.id, w.id, w.type, w.opened, e.id, w.text ORDER BY w.opened;

// Which vendor's PMs most often precede incidents within 14 days
MATCH (w:WorkOrder {type:'PM'})-[p:PRECEDED]->(i:Incident) WHERE p.gap_days <= 14
MATCH (w)-[:PERFORMED_BY]->(v)
RETURN v.name, count(DISTINCT i) AS incidents, count(DISTINCT w) AS pms ORDER BY incidents DESC;

// Incidents whose cause was inferred from alarms, with the evidence
MATCH (i:Incident)-[r:ROOT_CAUSE {provenance:'inferred'}]->(f)
RETURN i.id, i.ts, f.name, r.confidence, r.evidence_alarms ORDER BY i.ts;
```

More examples are in the agent's system prompt (`api/prompts/system.md`).

## Dump and restore

The built graph is committed as `db/neo4j.dump` (Neo4j 5 offline dump).

```bash
make restore   # stops Neo4j, neo4j-admin database load, starts it again
make dump      # the reverse; run it after `make kg` and commit the file
```

Or rebuild it from the committed files with `make schema && make kg`.
