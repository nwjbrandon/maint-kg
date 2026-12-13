"""Generate the SVG diagrams in docs/diagrams/ (standard library only).

    uv run python docs/diagrams/gen_diagrams.py
"""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).parent
FONT = "font-family='Inter, Helvetica, Arial, sans-serif'"
PALETTE = {"src": ("#f1f5f9", "#64748b"), "stage": ("#e0f2fe", "#0369a1"), "store": ("#dcfce7", "#15803d"),
           "llm": ("#fef3c7", "#b45309"), "app": ("#ede9fe", "#6d28d9"), "eval": ("#fee2e2", "#b91c1c")}


class Svg:
    def __init__(self, w, h):
        self.w, self.h, self.parts = w, h, []
        self.parts.append("<defs><marker id='a' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
                          "<path d='M0,0 L10,5 L0,10 z' fill='#475569'/></marker></defs>")
        self.parts.append(f"<rect width='{w}' height='{h}' fill='white'/>")

    def box(self, x, y, w, h, title, sub="", kind="stage"):
        fill, stroke = PALETTE[kind]
        h = max(h, 34 + 13 * len(sub.split("\n")) if sub else h)
        self.parts.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='8' fill='{fill}' stroke='{stroke}' stroke-width='1.5'/>")
        ty = y + (h / 2 + 5 if not sub else h / 2 - 3)
        self.parts.append(f"<text x='{x + w / 2}' y='{ty}' text-anchor='middle' {FONT} font-size='13' font-weight='600' fill='#0f172a'>{escape(title)}</text>")
        for i, line in enumerate(sub.split("\n") if sub else []):
            self.parts.append(f"<text x='{x + w / 2}' y='{ty + 16 + 13 * i}' text-anchor='middle' {FONT} font-size='10.5' fill='#334155'>{escape(line)}</text>")
        return (x, y, w, h)

    def arrow(self, a, b, label="", dashed=False, side=("r", "l")):
        def pt(bx, s):
            x, y, w, h = bx
            return {"r": (x + w, y + h / 2), "l": (x, y + h / 2), "t": (x + w / 2, y), "b": (x + w / 2, y + h)}[s]
        (x1, y1), (x2, y2) = pt(a, side[0]), pt(b, side[1])
        dash = " stroke-dasharray='5,4'" if dashed else ""
        if side[0] in "rl" and side[1] in "rl" and abs(y1 - y2) > 2:
            mx = (x1 + x2) / 2
            d = f"M{x1},{y1} C{mx},{y1} {mx},{y2} {x2},{y2}"
        else:
            d = f"M{x1},{y1} L{x2},{y2}"
        self.parts.append(f"<path d='{d}' fill='none' stroke='#475569' stroke-width='1.4'{dash} marker-end='url(#a)'/>")
        if label:
            self.parts.append(f"<text x='{(x1 + x2) / 2}' y='{(y1 + y2) / 2 - 5}' text-anchor='middle' {FONT} font-size='10' fill='#475569'>{escape(label)}</text>")

    def text(self, x, y, s, size=12, weight="400", color="#0f172a", anchor="start"):
        self.parts.append(f"<text x='{x}' y='{y}' text-anchor='{anchor}' {FONT} font-size='{size}' font-weight='{weight}' fill='{color}'>{escape(s)}</text>")

    def save(self, name):
        (OUT / name).write_text(f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {self.w} {self.h}' width='{self.w}' height='{self.h}'>"
                                + "".join(self.parts) + "</svg>\n")


def pipeline():
    s = Svg(1180, 560)
    s.text(20, 30, "Ingestion pipeline (uv run kg all) and chat", 16, "700")
    lb = s.box(20, 60, 170, 56, "LBNL FDD + Brick", "Brick TTL models, fault list", "src")
    gen = s.box(20, 140, 170, 56, "generate_site/docs", "synthetic site + documents\n+ ground truth", "src")
    csvs = s.box(20, 240, 170, 46, "CSV exports", "work orders, alarms", "src")
    docs = s.box(20, 320, 170, 46, "Markdown / PDF", "incident reports, SOPs", "src")
    b1 = s.box(250, 60, 170, 56, "1 load-brick", "class hierarchy -> labels\nalias table, FailureModes")
    b2 = s.box(250, 236, 170, 54, "2 load-structured", "WO, alarms, vendors\n(source_row kept)")
    b3 = s.box(250, 316, 170, 54, "3 parse", "sections -> chunks\nbge-small embeddings")
    b4 = s.box(470, 316, 170, 54, "4 extract", "header rules + LLM JSON\nchunk_id, span, confidence")
    b5 = s.box(690, 316, 170, 54, "5 resolve", "alias -> fuzzy -> embedding\n-> LLM adjudication")
    rq = s.box(690, 410, 170, 46, "review_queue.jsonl", "confidence < 0.75", "eval")
    b6 = s.box(690, 220, 170, 54, "6 link", "PRECEDED, SHOULD_FOLLOW,\ninferred ROOT_CAUSE")
    llm = s.box(470, 420, 170, 46, "Claude", "Bedrock or Anthropic API", "llm")
    neo = s.box(930, 140, 210, 70, "Neo4j 5", "graph + vector index\n(db/neo4j.dump)", "store")
    api = s.box(930, 300, 210, 56, "FastAPI /chat (SSE)", "Claude tool-use agent\n8 tools, read-only Cypher", "app")
    web = s.box(930, 410, 210, 56, "React + Cytoscape", "chat | graph | inspector", "app")
    s.arrow(lb, b1); s.arrow(gen, b1, side=("r", "l")); s.arrow(csvs, b2); s.arrow(docs, b3)
    s.arrow(b3, b4); s.arrow(b4, b5); s.arrow(b5, rq, side=("b", "t")); s.arrow(b5, b6, side=("t", "b"))
    s.arrow(b4, llm, dashed=True, side=("b", "t")); s.arrow(b5, llm, dashed=True, side=("b", "r"))
    s.arrow(b1, neo); s.arrow(b2, neo); s.arrow(b6, neo, side=("r", "l"))
    s.arrow(neo, api, "read tx", side=("b", "t")); s.arrow(api, web, "SSE", side=("b", "t"))
    s.text(20, 520, "Every stage is idempotent: MERGE on id, documents skipped when sha256 is unchanged, LLM responses cached by (doc sha, prompt version).", 11, color="#475569")
    s.save("pipeline.svg")


def graph_model():
    s = Svg(1180, 640)
    s.text(20, 30, "Graph model", 16, "700")
    P = {}

    def n(key, x, y, label, props, kind):
        P[key] = s.box(x, y, 150, 46, label, props, kind)

    n("site", 30, 60, "Site", "Terminal X", "src"); n("level", 30, 150, "Level", "L1-L3", "src")
    n("zone", 30, 250, "Zone", "12, e.g. ZONE-L2-E", "src"); n("space", 30, 350, "Space", "36", "src")
    n("eq", 260, 250, "Equipment", "AHU VAV Fan Coil Damper\nFilter Sensor", "store"); n("point", 260, 380, "Point", "brick_class, unit", "store")
    n("alarm", 260, 500, "Alarm", "ts, kind", "store")
    n("inc", 520, 250, "Incident", "ts, severity, actions[]", "app"); n("fm", 520, 80, "FailureMode", "7, from LBNL", "llm")
    n("sym", 520, 400, "Symptom", "10", "llm"); n("wo", 780, 400, "WorkOrder", "PM / CM / INSP", "app")
    n("ven", 780, 520, "Vendor / Team", "", "src"); n("sop", 780, 80, "SOP", "version, effective window", "app")
    n("step", 1000, 80, "SOPStep", "n, text", "app"); n("chunk", 1000, 250, "Chunk", "text, embedding", "eval")
    n("doc", 1000, 400, "Document", "sha256", "eval")
    A = s.arrow
    A(P["level"], P["site"], "PART_OF", side=("t", "b")); A(P["zone"], P["level"], "PART_OF", side=("t", "b")); A(P["space"], P["zone"], "PART_OF", side=("t", "b"))
    A(P["eq"], P["zone"], "FEEDS / LOCATED_IN", side=("l", "r")); A(P["eq"], P["point"], "HAS_POINT", side=("b", "t")); A(P["alarm"], P["point"], "ON_POINT", side=("t", "b"))
    A(P["inc"], P["eq"], "AFFECTED", side=("l", "r")); A(P["inc"], P["fm"], "ROOT_CAUSE {stated|inferred}", side=("t", "b"))
    A(P["inc"], P["sym"], "HAS_SYMPTOM", side=("b", "t")); A(P["inc"], P["wo"], "", side=("r", "l")); s.text(640, 380, "RESOLVED_BY", 10, color="#475569")
    A(P["wo"], P["inc"], "", dashed=True, side=("t", "r")); s.text(800, 330, "PRECEDED {gap_days}", 10, color="#475569"); A(P["wo"], P["ven"], "PERFORMED_BY", side=("b", "t"))
    A(P["inc"], P["sop"], "SHOULD_FOLLOW", side=("r", "l")); A(P["sop"], P["fm"], "APPLIES_TO", side=("l", "r")); A(P["sop"], P["step"], "HAS_STEP")
    A(P["inc"], P["alarm"], "TRIGGERED_BY", side=("b", "r")); A(P["chunk"], P["doc"], "PART_OF", side=("b", "t"))
    s.text(935, 475, "every fact: (x)-[:MENTIONED_IN {span}]->(Chunk)", 10.5, color="#475569")
    s.text(20, 620, "Equipment also has (Equipment)-[:HAS_PART]->(Equipment); SOP versions are chained by (SOP)-[:SUPERSEDES]->(SOP). Every node has a unique id and the extra :Node label.", 11, color="#475569")
    s.save("graph-model.svg")


if __name__ == "__main__":
    pipeline()
    graph_model()
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("*.svg"))))
