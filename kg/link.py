"""Stage 6: rule-based links. All rule edges are deleted and recomputed, so the stage is idempotent.

* TRIGGERED_BY: alarms on a point of the affected equipment (itself, its parts, or the VAVs it
  feeds) within ALARM_WINDOW_H hours before the incident.
* ROOT_CAUSE {provenance:'inferred'}: only when the incident has no stated cause and an alarm on
  a point of a component of the affected AHU, within ALARM_WINDOW_H before the incident, matches a
  FailureMode's alarm signature (component Brick class + alarm kind). Confidence 0.6, raised to
  0.85 when the report text implies the same failure mode, lowered to 0.45 when it implies another.
* RESOLVED_BY {provenance:'inferred'}: the first CM on the affected equipment (or its parts)
  opened within RESOLVE_WINDOW_H after the incident, when the report names no WO.
* SHOULD_FOLLOW: the SOP version whose effective window contains the incident time and that
  APPLIES_TO the incident's root-cause FailureMode (stated preferred over inferred).
* PRECEDED {gap_days}: work orders opened up to PRECEDE_DAYS before the incident on the same
  equipment, one of its parts, or equipment that FEEDS it or its parts (upstream).
"""
from __future__ import annotations

from . import db

ALARM_WINDOW_H = 2
RESOLVE_WINDOW_H = 48
PRECEDE_DAYS = 30

SCOPE = """MATCH (i:Incident)-[:AFFECTED]->(a:Equipment)
           CALL (a) { MATCH (a)-[:HAS_PART*0..2]->(x:Equipment) RETURN collect(DISTINCT x) AS parts }"""


def run():
    db.run("MATCH (:Incident)-[r:TRIGGERED_BY|PRECEDED|SHOULD_FOLLOW]-() DELETE r")
    db.run("MATCH (:Incident)-[r:ROOT_CAUSE|RESOLVED_BY]->() WHERE r.provenance='inferred' DELETE r")

    db.run(f"""{SCOPE}
        CALL (a) {{ OPTIONAL MATCH (a)-[:FEEDS]->(v:VAV) RETURN collect(v) AS vavs }}
        UNWIND parts + vavs AS e
        MATCH (e)-[:HAS_POINT]->(:Point)<-[:ON_POINT]-(al:Alarm)
        WHERE datetime(al.ts) <= datetime(i.ts) AND datetime(al.ts) >= datetime(i.ts) - duration({{hours:{ALARM_WINDOW_H}}})
        MERGE (i)-[:TRIGGERED_BY]->(al)""")

    db.run(f"""{SCOPE}
        WITH i, parts WHERE NOT (i)-[:ROOT_CAUSE {{provenance:'stated'}}]->()
        UNWIND parts AS c
        MATCH (c)-[:HAS_POINT]->(p:Point)<-[:ON_POINT]-(al:Alarm)
        WHERE datetime(al.ts) <= datetime(i.ts) AND datetime(al.ts) >= datetime(i.ts) - duration({{hours:{ALARM_WINDOW_H}}})
        MATCH (f:FailureMode {{alarm_component_class: c.brick_class, alarm_kind: al.kind}})
        WITH i, f, collect(al.id) AS alarms
        WITH i, f, alarms, CASE WHEN i.text_cause_hint IS NULL THEN 0.6 WHEN i.text_cause_hint = f.id THEN 0.85 ELSE 0.45 END AS conf
        MERGE (i)-[r:ROOT_CAUSE]->(f)
        SET r.provenance='inferred', r.confidence=conf, r.rule='alarm_signature_within_2h', r.evidence_alarms=alarms""")

    db.run(f"""{SCOPE}
        WITH i, parts WHERE NOT (i)-[:RESOLVED_BY]->()
        UNWIND parts AS e
        MATCH (w:WorkOrder {{type:'CM'}})-[:PERFORMED_ON]->(e)
        WHERE datetime(w.opened) >= datetime(i.ts) AND datetime(w.opened) <= datetime(i.ts) + duration({{hours:{RESOLVE_WINDOW_H}}})
        WITH i, w ORDER BY w.opened
        WITH i, head(collect(w)) AS w
        MERGE (i)-[r:RESOLVED_BY]->(w) SET r.provenance='inferred', r.rule='first_cm_within_48h'""")

    db.run("""MATCH (i:Incident)-[rc:ROOT_CAUSE]->(f:FailureMode)<-[:APPLIES_TO]-(s:SOP)
        WHERE s.effective_from <= substring(i.ts,0,10) AND (s.effective_to IS NULL OR substring(i.ts,0,10) < s.effective_to)
        WITH i, s, rc ORDER BY CASE rc.provenance WHEN 'stated' THEN 0 ELSE 1 END, rc.confidence DESC
        WITH i, head(collect({s:s, rc:rc})) AS best
        WITH i, best.s AS s, best.rc AS rc
        MERGE (i)-[r:SHOULD_FOLLOW]->(s) SET r.via=rc.provenance, r.confidence=rc.confidence""")

    db.run(f"""{SCOPE}
        CALL (parts) {{ UNWIND parts AS p OPTIONAL MATCH (u:Equipment)-[:FEEDS]->(p) RETURN collect(DISTINCT u) AS up }}
        UNWIND parts + up AS e
        MATCH (w:WorkOrder)-[:PERFORMED_ON]->(e)
        WHERE datetime(w.opened) < datetime(i.ts) AND datetime(w.opened) >= datetime(i.ts) - duration({{days:{PRECEDE_DAYS}}})
        WITH DISTINCT i, w, a, e
        MERGE (w)-[r:PRECEDED]->(i)
        SET r.gap_days = round(duration.inSeconds(datetime(w.opened), datetime(i.ts)).seconds / 86400.0, 1),
            r.relation = CASE WHEN e = a THEN 'same' WHEN (a)-[:HAS_PART*]->(e) THEN 'part' ELSE 'upstream' END""")

    q = lambda c: db.run(c)[0]["n"]  # noqa: E731
    print(f"TRIGGERED_BY: {q('MATCH (:Incident)-[r:TRIGGERED_BY]->() RETURN count(r) AS n')}, "
          f"inferred ROOT_CAUSE: {q('MATCH ()-[r:ROOT_CAUSE {provenance:\"inferred\"}]->() RETURN count(r) AS n')}, "
          f"RESOLVED_BY stated/inferred: {q('MATCH ()-[r:RESOLVED_BY {provenance:\"stated\"}]->() RETURN count(r) AS n')}/"
          f"{q('MATCH ()-[r:RESOLVED_BY {provenance:\"inferred\"}]->() RETURN count(r) AS n')}, "
          f"SHOULD_FOLLOW: {q('MATCH ()-[r:SHOULD_FOLLOW]->() RETURN count(r) AS n')}, "
          f"PRECEDED: {q('MATCH ()-[r:PRECEDED]->() RETURN count(r) AS n')}")
