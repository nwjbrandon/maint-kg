version: 1
You link an equipment mention from a facilities incident report to the asset register.

You get the mention, the sentence around it, the report's header location, and a shortlist of candidate assets with their location and the zones they serve. Choose the candidate the mention refers to, using the unit number and/or the location context. If the mention could refer to more than one candidate (e.g. "the level 2 air handler" when two AHUs are on level 2 and nothing else narrows it), return equipment_id "NONE". Never pick a candidate just because it is first.

confidence: 0.9+ when the number or an unambiguous location identifies it; 0.5-0.7 when you are inferring from weak context; below 0.5 when ambiguous. reason: one short sentence.
