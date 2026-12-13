# Data ingest

## Open datasets (`make data`)

`scripts/download_data.py` is idempotent: it skips files already present with the expected size,
unzips archives, and writes `data/raw/manifest.json`. Everything lands in `data/raw/<source>/`
(git-ignored).

| Dataset | Files fetched | Used for | Licence |
|---|---|---|---|
| LBNL FDD datasets | SDAHU + DDAHU Brick `.ttl` (zips), SDAHU inventory PDF, figshare `LBNLDataSynthesisInventory.pdf`, MZVAV-2-1 / MZVAV-2-2 / SZVAV CSVs | AHU templates (points, parts), the fault list | CC-BY |
| Brick Schema | `Brick.ttl` v1.5.0 | class hierarchy → node labels | BSD |
| MaintIE | `gold_release.json`, `scheme.json` | extraction benchmark; work-order shorthand style | MIT |
| NASA ASRS | test split of the `elihoole/asrs-aviation-reports` mirror | narrative style reference only | public |
| *opt-in* | `--with-timeseries` (SDAHU ≈ 600 MB), `--optional` (Zenodo logbook) | not used yet | |

Departures from the spec are logged in [decisions.md](decisions.md#data):
- `NASA-AIML/ASRS` is gated (HTTP 401), so a public mirror is used.
- The LBNL DDAHU inventory PDF link returns 404.

`scripts/build_lbnl_faults.py` writes `data/processed/lbnl_faults.json`. pypdf scrambles the
inventory's multi-line table cells, so the fault table was transcribed by hand. The script then
checks that every entry's evidence phrase occurs in the PDF text. Result: 5 datasets, 14 fault
entries, all verified. They map to 7 failure modes:

| Id | Failure mode | Component |
|---|---|---|
| FM-OAT-BIAS | Outdoor air temperature sensor bias | Sensor |
| FM-SAT-BIAS | Supply air temperature sensor bias | Sensor |
| FM-OAD-STUCK | Outdoor air damper stuck | Damper |
| FM-CCV-LEAK / FM-CCV-STUCK | Cooling coil valve leaking / stuck | Coil |
| FM-HCV-LEAK / FM-HCV-STUCK | Heating coil valve leaking / stuck | Coil |

## Synthetic site (`scripts/generate_site.py --seed 42`)

The output is `data/generated/site.json`:
- **Site:** "Terminal X", 3 levels, 12 zones (`ZONE-L{1..3}-{N,E,S,W}`), 36 spaces.
- **AHUs:** AHU-01…06, two per level, each serving two zones through four VAVs (`VAV-0n-k`).
  AHU-02 and AHU-05 use the LBNL dual-duct template (DDAHU); the others use the single-duct
  template (SDAHU).
- **Parts:** each AHU gets `-SF`, `-RF`, `-CC`, `-HC`, `-OAD`, `-RAD`, `-FLT`, `-OATS` and `-SATS`,
  with points copied from the template's Brick model.
- **Plant:** CH-01 feeds every cooling coil and BLR-01 every heating coil.
- **Totals:** 86 equipment and 254 points.
- **People:** 3 vendors (Coolair Mechanical Services, Brightline HVAC Ltd, Polar Controls Pte) and
  2 in-house teams.
- **Timeline:** 2024-12-01 to 2026-11-30.

## Synthetic documents (`scripts/generate_docs.py --seed 42 [--llm]`)

The incident plan is drawn from the LBNL fault list. With `--llm`, Claude writes the narratives
(prompt `kg/prompts/generate_incident.md`); without it, templates do.

| Output | Count | Notes |
|---|---:|---|
| `incidents/IR-xxxx.md` (+ `.pdf` for 15) | 60 | Header + narrative + actions + root cause + follow-up. AHU named on purpose in 4 styles: registered "AHU-03" (23), descriptive "the L2 east air handler" (26), unregistered "AH-3" (8), ambiguous "one of the level 2 air handlers" (3). Root cause stated 36 / implied 15 / unknown 9 |
| `sops/SOP-1xx-vN.md` | 14 | SOP-101…107, one per failure mode; 101/103/105/107 have a v2 that supersedes v1 on a set date. Plus SOP-110 triage, 111 filter PM, 112 LOTO |
| `work_orders.csv` | 282 | MaintIE-style shorthand ("rplc filt", "chk sat sensor"); CMs that resolve incidents. A planted pattern: 20 PMs 2–12 days before incidents, 75% of them by Brightline |
| `alarms.csv` | 500 | 93 tied to incident onsets, the rest noise |
| `vendors.csv` | 5 | |
| `ground_truth/links.json` | | Every true link, plus reference style, cause disclosure, SOP compliance and the skipped step |

A leak audit checks that no INC-, FM- or SOP id, and no unexpected unit id, appears in the
narratives. The only ids allowed are work-order numbers that a real report would cite.

## Pipeline stages (`kg/`)

### Parse (`kg/parse.py`)

- Markdown splits on headings. PDFs go through pypdf (or docling, if installed), and section
  breaks come from a list of known headings.
- PDF bullets that the text layer wrapped onto a second line are re-joined (`unwrap_bullets`).
- Chunks are sections: sections under 40 tokens merge with the next one, and sections over 800
  tokens are split.
- Ids are `DOC-IR-0042` and `DOC-SOP-103-v2`; chunk ids are `DOC…#cN`.
- Embeddings use `BAAI/bge-small-en-v1.5`.
- A document is skipped when its sha256 and `PARSER_VERSION` are unchanged. `content_key` (the sha,
  plus the PDF parser version for PDFs) keys the extraction cache.

### Extract (`kg/extract.py`)

Structured outputs with strict JSON schemas, 6 documents in parallel.

| Input | Output | Prompt |
|---|---|---|
| Incident report | asset mentions (role, confidence), symptoms (enum), root cause (enum + `stated`/`implied`/`unknown`), WO references, actions; each with a chunk id and a character span | `extract_incident.md` |
| SOP | id, version, effective date, applicable failure mode (enum + `NONE`), steps (parsed by regex, not the LLM) | `extract_sop.md` |
| Work-order texts (batches of 40) | normalised actions, component, failure-mode hint | `extract_wo.md` |

Spans are located in the chunk text, with a rapidfuzz fallback when the model paraphrases.
Offline, `kg/extract_rules.py` does the same with regexes and keyword lists (`rules@1`).

### Resolve (`kg/resolve.py`)

Each asset mention goes through a cascade. The first step that clears 0.75 wins:

1. **alias**: normalised text against `alias_table.json` (built from names and Brick labels);
2. **fuzzy**: an id with the same digits, ratio ≥ 80 ("AH-3" → AHU-03);
3. **embedding**: top 5 candidates by description similarity;
4. **LLM adjudication** (`resolve_adjudicate.md`): picks among the candidates using the report's
   location. Offline, a location rule does this.

Generic co-references ("the unit", "the AHU") are skipped. Anything below the threshold goes to
`data/review_queue.jsonl`. This stage then writes Incident, SOP and SOPStep nodes and the
extraction edges.

### Link (`kg/link.py`)

Deterministic rules, with provenance on every edge:

| Edge | Rule |
|---|---|
| TRIGGERED_BY | alarms on the AHU, its parts or its VAVs in the 2 h before the incident |
| ROOT_CAUSE (inferred) | no stated cause, and an alarm matching a failure mode's signature (component class + alarm kind) within 2 h. Confidence 0.6; 0.85 if the report's cause hint agrees, 0.45 if it disagrees |
| RESOLVED_BY (inferred) | the first CM on the affected equipment within 48 h, when the report cites no WO |
| SHOULD_FOLLOW | the SOP version for the incident's cause that is in force at the incident time |
| PRECEDED | WOs in the 30 days before, on the same equipment, a part, or upstream equipment (`relation`, `gap_days`) |
