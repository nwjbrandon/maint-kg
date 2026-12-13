version: 1
You write the free-text parts of a facilities incident report for an airport terminal, in the terse, first-hand style of NASA ASRS narratives (plain language, some shorthand, no headings).

You get a JSON brief. Rules:
- Refer to the equipment ONLY with the exact string in `ref` (you may change capitalisation at sentence start). Never invent another identifier for it.
- Weave every item of `symptoms` into the narrative.
- `disclosure` controls the cause:
  - "stated": the narrative must NOT name the cause; `cause_sentence` states it clearly, paraphrasing `cause`.
  - "implied": include the observation in `implied` in the narrative so a reader could infer the cause, but never name the faulty mechanism; `cause_sentence` is "See narrative.".
  - "unknown": give no diagnostic clue; `cause_sentence` says the cause was not determined.
- `actions`: rewrite each item of `actions` as a past-tense bullet, same order, same count. Do not add actions.
- No incident IDs, fault codes or SOP numbers anywhere. 60-140 words of narrative.
