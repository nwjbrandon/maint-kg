"""Stage 1: asset backbone from the Brick ontology + LBNL Brick models + the generated site.

* Brick.ttl gives the class hierarchy, used to map each brick_class to a schema sub-label
  (AHU, VAV, Fan, Coil, Damper, Filter, Sensor) by walking rdfs:subClassOf.
* The LBNL TTL models are the AHU type templates (recorded on each AHU as `template`).
* Also seeds the FailureMode and Symptom vocabularies and writes the alias table.
"""
from __future__ import annotations

import json
from functools import lru_cache

from rdflib import Graph, Namespace, RDFS

from . import config, db, vocab

BRICK = Namespace("https://brickschema.org/schema/Brick#")
SUBLABELS = ["AHU", "VAV", "Fan", "Coil", "Damper", "Filter", "Sensor"]
SUBLABEL_ROOT = {"AHU": "AHU", "VAV": "Terminal_Unit", "Fan": "Fan", "Coil": "Coil", "Damper": "Damper",
                 "Filter": "Filter", "Sensor": "Sensor"}
ALIAS_TABLE = config.PROCESSED / "alias_table.json"


@lru_cache(maxsize=1)
def brick_graph() -> Graph:
    return Graph().parse(config.RAW / "brick" / "Brick.ttl")


def superclasses(cls: str) -> set[str]:
    g = brick_graph()
    seen, todo = set(), [BRICK[cls]]
    while todo:
        c = todo.pop()
        for p in g.objects(c, RDFS.subClassOf):
            if str(p).startswith(str(BRICK)) and p not in seen:
                seen.add(p)
                todo.append(p)
    return {str(s).split("#")[1] for s in seen} | {cls}


def sublabel(brick_class: str) -> str | None:
    sup = superclasses(brick_class)
    if brick_class == "VAV" or "Variable_Air_Volume_Box" in sup:
        return "VAV"
    for lab in SUBLABELS:
        if SUBLABEL_ROOT[lab] in sup:
            return lab
    return None


def build_alias_table(site: dict) -> dict:
    table = {}
    for e in site["equipment"]:
        brick_label = e.get("template_node", "").split("#")[-1] or None
        table[e["id"]] = {"canonical": e["name"], "brick_class": e["brick_class"], "brick_label": brick_label,
                          "aliases": sorted(set(e["aliases"] + [e["id"], e["name"]]))}
    return table


def run():
    site = json.loads((config.GENERATED / "site.json").read_text())
    s = site["site"]
    db.run("MERGE (n:Node {id:$id}) SET n:Site, n.name=$name, n.brick_class='Site', n.source='site.json'", **s)
    db.write_batches("""UNWIND $rows AS r MERGE (n:Node {id:r.id}) SET n:Level, n.name=r.name, n.source='site.json'
                        WITH n, r MATCH (s:Site {id:r.site}) MERGE (n)-[:PART_OF]->(s)""", site["levels"])
    db.write_batches("""UNWIND $rows AS r MERGE (n:Node {id:r.id}) SET n:Zone, n.name=r.name, n.long_name=r.long_name, n.source='site.json'
                        WITH n, r MATCH (l:Level {id:r.level}) MERGE (n)-[:PART_OF]->(l)""", site["zones"])
    db.write_batches("""UNWIND $rows AS r MERGE (n:Node {id:r.id}) SET n:Space, n.name=r.name, n.source='site.json'
                        WITH n, r MATCH (z:Zone {id:r.zone}) MERGE (n)-[:PART_OF]->(z)""", site["spaces"])

    unmapped = set()
    rows = []
    for e in site["equipment"]:
        lab = sublabel(e["brick_class"])
        if lab is None:
            unmapped.add(e["brick_class"])
        rows.append({"id": e["id"], "label": lab, "props": {"name": e["name"], "brick_class": e["brick_class"], "aliases": e["aliases"],
                     "template": e.get("template"), "source": "site.json"}, "parent": e["parent"], "located_in": e["located_in"], "feeds": e["feeds"]})
    for lab in [None, *SUBLABELS]:
        part = [r for r in rows if r["label"] == lab]
        extra = f", n:{lab}" if lab else ""
        db.write_batches(f"UNWIND $rows AS r MERGE (n:Node {{id:r.id}}) SET n:Equipment{extra}, n += r.props", part)
    db.write_batches("""UNWIND $rows AS r MATCH (c:Equipment {id:r.id}) MATCH (p:Equipment {id:r.parent}) MERGE (p)-[:HAS_PART]->(c)""",
                     [r for r in rows if r["parent"]])
    db.write_batches("""UNWIND $rows AS r MATCH (e:Equipment {id:r.id}) MATCH (l:Node {id:r.located_in}) MERGE (e)-[:LOCATED_IN]->(l)""", rows)
    db.write_batches("""UNWIND $rows AS r MATCH (a:Equipment {id:r.id}) UNWIND r.feeds AS f MATCH (b:Node {id:f})
                        WHERE b:Equipment OR b:Zone MERGE (a)-[:FEEDS]->(b)""", [r for r in rows if r["feeds"]])
    db.write_batches("""UNWIND $rows AS r MERGE (n:Node {id:r.id}) SET n:Point, n.name=r.name, n.brick_class=r.brick_class, n.unit=r.unit, n.source='site.json'
                        WITH n, r MATCH (e:Equipment {id:r.equipment}) MERGE (e)-[:HAS_POINT]->(n)""", site["points"])

    fms = list(vocab.failure_modes().values())
    for f in fms:
        f["alarm_component_class"], f["alarm_kind"] = vocab.ALARM_SIGNATURES[f["id"]]
    db.write_batches("UNWIND $rows AS r MERGE (n:Node {id:r.id}) SET n:FailureMode, n += r, n.source='lbnl_faults.json'", fms)
    db.write_batches("UNWIND $rows AS r MERGE (n:Node {id:r.id}) SET n:Symptom, n.name=r.name, n.keywords=r.kw, n.source='vocab'",
                     [{"id": k, "name": v[0], "kw": v[1]} for k, v in vocab.SYMPTOMS.items()])

    table = build_alias_table(site)
    ALIAS_TABLE.write_text(json.dumps(table, indent=1))
    c = db.counts()["labels"]
    print(f"backbone: {c.get('Site',0)} site, {c.get('Level',0)} levels, {c.get('Zone',0)} zones, {c.get('Space',0)} spaces, "
          f"{c.get('Equipment',0)} equipment ({c.get('AHU',0)} AHU, {c.get('VAV',0)} VAV), {c.get('Point',0)} points, "
          f"{c.get('FailureMode',0)} failure modes, {c.get('Symptom',0)} symptoms")
    if unmapped:
        print(f"brick classes without a schema sub-label (kept as plain Equipment): {sorted(unmapped)}")
    print(f"alias table: {len(table)} entries -> {ALIAS_TABLE.relative_to(config.ROOT)}")
