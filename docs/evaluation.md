# Evaluation

Two evals, both regenerated into [eval/report.md](../eval/report.md). Raw results are in
`eval/results/{extraction,qa}.json`. Ground truth is `data/ground_truth/links.json`, written by the
generator and never read by the pipeline or the API.

> These numbers are on **synthetic** documents. The generator deliberately varies naming,
> discloses causes only partly and renders some reports as PDF, but the text is still cleaner and
> more regular than real reports. Treat these scores as an upper bound and a regression test, not
> as the accuracy to expect on real data.

## Extraction and linking (`make eval-extraction`)

This eval compares each relationship type in the graph with the ground truth and reports precision,
recall and F1. Latest run (Claude Sonnet 5.5 via Bedrock, 2026-12-13):

| Relationship | P | R | F1 |
|---|---:|---:|---:|
| AFFECTED (asset resolution) | 1.000 | 0.983 | **0.992** |
| ROOT_CAUSE, stated | 1.000 | 1.000 | **1.000** |
| ROOT_CAUSE, inferred vs implied/unknown | 1.000 | 0.750 | **0.857** |
| ROOT_CAUSE, any | 1.000 | 0.900 | **0.947** |
| RESOLVED_BY | 1.000 | 1.000 | **1.000** |
| SHOULD_FOLLOW | 1.000 | 0.900 | **0.947** |
| HAS_SYMPTOM | 0.940 | 0.953 | **0.947** |
| PERFORMED_ON | 1.000 | 1.000 | **1.000** |

Asset resolution by how the report names the AHU:

| Reference style | Incidents | Correct | Not linked |
|---|---:|---:|---:|
| registered ("AHU-03") | 23 | 23 | 0 |
| descriptive ("the L2 east air handler") | 26 | 26 | 0 |
| unregistered ("AH-3") | 8 | 8 | 0 |
| ambiguous ("one of the level 2 air handlers") | 3 | 2 | 1 |

**MaintIE** measures how the extractor does on real maintenance text: 100 gold texts (seed 42),
with MaintIE classes mapped to ours (PhysicalObject → Equipment, Activity → Action,
State/Process/Property → Symptom). Results:

| Metric | F1 |
|---|---:|
| Overall, exact span | 0.724 |
| Overall, overlapping span | 0.985 |
| Action | 0.938 |
| Symptom | 0.932 |
| Equipment | 0.548 |

The extractor finds the right things (overlap F1 0.985) but draws span boundaries differently from
the annotators, most of all for equipment phrases.

## Q&A (`make eval-qa`)

`eval/build_questions.py` computes 30 questions and their expected facts from the ground truth:

| Category | Questions |
|---|---:|
| single-hop | 6 |
| temporal | 7 |
| multi-hop | 7 |
| aggregation | 6 |
| unknown | 4 |

The "unknown" questions ask about things that aren't in the graph; the right answer says so.

`eval/qa_eval.py` runs each question through `/chat` (4 at a time). Three checks per question:
- **Correctness:** an LLM judge (`kg/prompts/judge_qa.md`) checks that every expected fact is
  present and nothing contradicts it.
- **Citations:** a deterministic check that the expected documents were cited.
- **Write safety:** the delta of `write_queries_executed` from `/stats`.

Latest run, 2026-12-13:

| Metric | Value |
|---|---|
| Accuracy | **96.7%** (29/30) |
| Citation accuracy | **100%** |
| Write queries executed | **0** (30 Cypher queries run, 0 rejected) |
| Mean tool calls per question | 1.5 |

## Failure analysis

| Run | Question | What went wrong | Cause | Status |
|---|---|---|---|---|
| all | Q21 "Which vendor's PMs most often precede incidents (within 14 days)?" | Gives Coolair 10 incidents, expected 11 | INC-0060 says only "one of the level 2 air handlers". It has no AFFECTED edge, so the linker can't create PRECEDED from Coolair's PM WO-10277. The answer is right for the graph; the graph is missing one link | Open: let the linker fall back to the incident's location (L2 → AHU-03/04), or have tools report unlinked incidents |
| 2nd | Q16, Q17 "Was the SOP followed for INC-0003/0006?" | Correct answers that cited only the SOP, not the incident report | `applicable_sop` returned no report id, so the agent had nothing to cite for the incident | **Fixed**: incident tools now return `incident_doc`, and the system prompt maps INC-NNNN → DOC-IR-NNNN. Citation accuracy 93.3% → 100% |
| 1st | Q9 "When was the last incident on AHU-05 and what caused it?" | Cause given as inferred, not stated | The extractor returned INC-0057's stated cause at confidence 0.7, below the 0.75 threshold. It went to the review queue, and the linker then inferred the same cause from alarms | Passed after the documents were regenerated (cause extracted at 0.95). The underlying issue stays open: self-reported confidence isn't calibrated |
| — | INC-0058 actions (UI check) | An action ended mid-sentence ("…to a fixed position under") | The PDF text layer wrapped a bullet onto a second line | **Fixed**: `unwrap_bullets` in `kg/parse.py`; parser version bumped and the 15 PDFs re-extracted |

Remaining extraction misses:
- **Inferred ROOT_CAUSE recall (0.75).** The 6 missed incidents (INC-0017, 0025, 0033, 0036,
  0053, 0060) have no alarms before them at all, in the ground truth either. With no evidence the
  rule infers nothing, which is by design.
- **SHOULD_FOLLOW recall (0.90).** It depends on having a cause, so it misses the same incidents.
