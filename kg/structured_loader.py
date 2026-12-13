"""Stage 2: vendors/teams, work orders and alarms from CSV (CMMS / BMS exports).

Asset ids in these exports are canonical. Every node keeps `source` + `source_row` so each
fact traces back to a structured row.
"""
from __future__ import annotations

import csv

from . import config, db


def iso(ts: str) -> str | None:
    return f"{ts.replace(' ', 'T')}:00" if ts else None


def rows(name: str) -> list[dict]:
    with open(config.GENERATED / name, newline="") as f:
        return list(csv.DictReader(f))


def run():
    vt = rows("vendors.csv")
    for kind, label in (("vendor", "Vendor"), ("team", "Team")):
        db.write_batches(f"UNWIND $rows AS r MERGE (n:Node {{id:r.id}}) SET n:{label}, n.name=r.name, n.speciality=r.speciality, "
                         "n.source='vendors.csv'", [r for r in vt if r["kind"] == kind])

    wos = [{"id": r["wo_id"], "asset": r["asset_id"], "who": r["assigned_to"],
            "props": {"type": r["wo_type"], "opened": iso(r["opened"]), "closed": iso(r["closed"]), "text": r["text"],
                      "priority": r["priority"], "status": r["status"], "assigned_name": r["assigned_name"],
                      "source": "work_orders.csv", "source_row": i + 2}} for i, r in enumerate(rows("work_orders.csv"))]
    db.write_batches("""UNWIND $rows AS r MERGE (w:Node {id:r.id}) SET w:WorkOrder, w += r.props
                        WITH w, r MATCH (e:Equipment {id:r.asset}) MERGE (w)-[:PERFORMED_ON]->(e)
                        WITH w, r MATCH (v:Node {id:r.who}) WHERE v:Vendor OR v:Team MERGE (w)-[:PERFORMED_BY]->(v)""", wos)
    missing = db.run("MATCH (w:WorkOrder) WHERE NOT (w)-[:PERFORMED_ON]->() RETURN count(w) AS c")[0]["c"]

    alarms = [{"id": r["alarm_id"], "point": r["point_id"],
               "props": {"ts": iso(r["ts"]), "point_id": r["point_id"], "kind": r["kind"], "priority": r["priority"],
                         "source": "alarms.csv", "source_row": i + 2}} for i, r in enumerate(rows("alarms.csv"))]
    db.write_batches("""UNWIND $rows AS r MERGE (a:Node {id:r.id}) SET a:Alarm, a += r.props
                        WITH a, r MATCH (p:Point {id:r.point}) MERGE (a)-[:ON_POINT]->(p)""", alarms)
    print(f"loaded {len(vt)} vendors/teams, {len(wos)} work orders ({missing} without a matching asset), {len(alarms)} alarms")
