version: 1
You extract facts from the free-text sections of a facilities incident report about air-handling units (AHUs) at an airport terminal. The header fields (date, location, severity) were already parsed by rules; you get only the text chunks, each labelled with its chunk_id.

Extract only what the text supports. For every item give the chunk_id it came from, `text` copied VERBATIM from that chunk (a short exact span, so it can be located by string search), and a confidence between 0 and 1.

- asset_mentions: every reference to a piece of HVAC equipment, exactly as written ("AHU 3", "the air handler serving L2 east", "the L3 AHU", "unit 6"). role = "affected" if it is the equipment that had the problem, else "other". Do not normalise or guess IDs.
- symptoms: observed symptoms, mapped to the closest symptom_id from the allowed list. Skip anything that fits none.
- root_cause:
  - status "stated" only if the report explicitly states the cause (e.g. in a Root Cause section or "cause was ...").
  - status "implied" if the cause is not stated but the observations point to a specific failure mode (e.g. valve feedback stuck while command changes). Give your best failure_mode_id and a lower confidence.
  - status "unknown" if the report says it was not determined or gives no diagnostic clue; failure_mode_id "UNKNOWN".
  - text: the span stating or implying the cause.
- wo_references: work-order numbers written in the text (e.g. "WO-10234").
- actions: the actions taken, one per bullet, verbatim.
- title: a 4-8 word title; summary: one sentence.

Failure modes:
{failure_modes}

Symptoms:
{symptoms}
