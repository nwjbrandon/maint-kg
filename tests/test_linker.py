"""Linker rules on a tiny isolated graph (ids prefixed T-), cleaned up afterwards."""
import pytest

from kg import db, link

SETUP = """
CREATE (a:Node:Equipment:AHU {id:'T-AHU', brick_class:'AHU'})
CREATE (c:Node:Equipment:Coil {id:'T-AHU-CC', brick_class:'Chilled_Water_Coil'})
CREATE (ch:Node:Equipment {id:'T-CH', brick_class:'Chiller'})
CREATE (p:Node:Point {id:'T-AHU-CC.VLV'})
CREATE (a)-[:HAS_PART]->(c), (c)-[:HAS_POINT]->(p), (ch)-[:FEEDS]->(c)
CREATE (i:Node:Incident {id:'T-INC', ts:'2025-06-10T12:00:00'})-[:AFFECTED]->(a)
CREATE (al:Node:Alarm {id:'T-ALM', ts:'2025-06-10T11:00:00', kind:'VALVE_LEAK_SUSPECT'})-[:ON_POINT]->(p)
CREATE (old:Node:Alarm {id:'T-ALM-OLD', ts:'2025-06-10T08:00:00', kind:'VALVE_LEAK_SUSPECT'})-[:ON_POINT]->(p)
CREATE (w1:Node:WorkOrder {id:'T-WO-PART', type:'PM', opened:'2025-06-01T09:00:00'})-[:PERFORMED_ON]->(c)
CREATE (w2:Node:WorkOrder {id:'T-WO-UP', type:'INSP', opened:'2025-05-20T09:00:00'})-[:PERFORMED_ON]->(ch)
CREATE (w3:Node:WorkOrder {id:'T-WO-OLD', type:'PM', opened:'2025-04-01T09:00:00'})-[:PERFORMED_ON]->(a)
CREATE (w4:Node:WorkOrder {id:'T-WO-CM', type:'CM', opened:'2025-06-11T09:00:00'})-[:PERFORMED_ON]->(c)
CREATE (s1:Node:SOP {id:'T-SOP-v1', effective_from:'2024-01-01', effective_to:'2025-06-01'})
CREATE (s2:Node:SOP {id:'T-SOP-v2', effective_from:'2025-06-01', effective_to:null})
WITH s1, s2 MATCH (f:FailureMode {id:'FM-CCV-LEAK'}) CREATE (s1)-[:APPLIES_TO]->(f), (s2)-[:APPLIES_TO]->(f)
"""


@pytest.fixture
def mini(neo4j):
    db.run("MATCH (n:Node) WHERE n.id STARTS WITH 'T-' DETACH DELETE n")
    db.run(SETUP)
    link.run()
    yield
    db.run("MATCH (n:Node) WHERE n.id STARTS WITH 'T-' DETACH DELETE n")
    link.run()


def rel(q):
    return db.run(q)


def test_inferred_root_cause_from_alarm_within_2h(mini):
    r = rel("MATCH (:Incident {id:'T-INC'})-[r:ROOT_CAUSE]->(f) RETURN f.id AS f, r.provenance AS p, r.evidence_alarms AS ev")
    assert [(x["f"], x["p"]) for x in r] == [("FM-CCV-LEAK", "inferred")]
    assert r[0]["ev"] == ["T-ALM"]  # the 4h-old alarm is outside the window


def test_no_inferred_cause_when_stated_exists(mini):
    db.run("MATCH (i:Incident {id:'T-INC'}), (f:FailureMode {id:'FM-CCV-STUCK'}) CREATE (i)-[:ROOT_CAUSE {provenance:'stated', confidence:0.9}]->(f)")
    link.run()
    r = rel("MATCH (:Incident {id:'T-INC'})-[r:ROOT_CAUSE]->(f) RETURN f.id AS f, r.provenance AS p")
    assert [(x["f"], x["p"]) for x in r] == [("FM-CCV-STUCK", "stated")]


def test_preceded_same_part_upstream_within_30_days(mini):
    r = {x["w"]: x for x in rel("MATCH (w)-[p:PRECEDED]->(:Incident {id:'T-INC'}) RETURN w.id AS w, p.gap_days AS g, p.relation AS rel")}
    assert set(r) == {"T-WO-PART", "T-WO-UP"}  # T-WO-OLD is 70 days before, T-WO-CM is after
    assert r["T-WO-PART"]["rel"] == "part" and r["T-WO-UP"]["rel"] == "upstream"
    assert r["T-WO-PART"]["g"] == pytest.approx(9.1, abs=0.05)


def test_should_follow_picks_version_in_force(mini):
    r = rel("MATCH (:Incident {id:'T-INC'})-[:SHOULD_FOLLOW]->(s) RETURN s.id AS s")
    assert [x["s"] for x in r] == ["T-SOP-v2"]


def test_resolved_by_first_cm_within_48h(mini):
    r = rel("MATCH (:Incident {id:'T-INC'})-[r:RESOLVED_BY]->(w) RETURN w.id AS w, r.provenance AS p")
    assert [(x["w"], x["p"]) for x in r] == [("T-WO-CM", "inferred")]


def test_link_is_idempotent(mini):
    before = rel("MATCH ()-[r]->() RETURN count(r) AS c")[0]["c"]
    link.run()
    assert rel("MATCH ()-[r]->() RETURN count(r) AS c")[0]["c"] == before
