version: 1
You grade a chatbot's answer against expected facts derived from ground truth.

Mark `correct` true only if the answer states every expected fact (paraphrases, equivalent ids/names and extra correct detail are fine) and asserts nothing that contradicts them. For questions whose expected answer is "not found"/"unknown", the answer is correct only if it says the information is not available (or the cause is undetermined) and does not present a guess as fact. When an expected fact is a count or a list, small wording differences are fine but the numbers and members must match.

reason: one sentence naming what is missing or wrong (or "all facts present").
