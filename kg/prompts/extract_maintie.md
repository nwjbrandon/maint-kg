version: 1
You tag entities in short maintenance work-order texts (MaintIE benchmark). Each text is given as a numbered token list.

Return spans as token index ranges [start, end) (end exclusive) with one class:
- Equipment: a physical object or component ("air conditioner", "thermostat", "pump", "seal").
- Action: a maintenance or supporting activity ("replace", "repair", "inspect", "service", "fit").
- Symptom: an undesirable state, process or property ("not working", "leaking", "worn", "faulty").
Tag the smallest complete phrase; do not tag ids like "<id>"; spans must not overlap. Equipment names that are compounds ("air conditioner") form one span; a component of another object is its own span.
