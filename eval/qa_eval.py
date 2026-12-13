"""Run eval/questions.yaml through POST /chat and grade the answers with an LLM judge.

    uv run python eval/qa_eval.py [--api http://localhost:8000] [--only 1,5,7]

Correctness: LLM judge (kg/prompts/judge_qa.md) checks the answer against the expected facts.
Citations: deterministic: the answer must cite at least one expected doc id (when there are any)
and every cited id must exist in the knowledge graph.
Writes eval/results/qa.json and regenerates eval/report.md.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))

from kg import config, db, llm  # noqa: E402
from extraction_eval import RESULTS, write_report  # noqa: E402


def ask(api: str, question: str) -> dict:
    out = {"answer": "", "tools": [], "citations": [], "graph_nodes": 0, "error": None}
    with httpx.stream("POST", f"{api}/chat", json={"messages": [{"role": "user", "content": question}], "session_id": "eval"},
                      timeout=httpx.Timeout(600)) as r:
        event = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                d = json.loads(line[5:].strip())
                if event == "token":
                    out["answer"] += d["text"]
                elif event == "tool":
                    out["tools"].append(d)
                elif event == "citations":
                    out["citations"] = d
                elif event == "graph":
                    out["graph_nodes"] = len(d["nodes"])
                elif event == "error":
                    out["error"] = d["message"]
    return out


def judge(q: dict, answer: str) -> dict:
    prompt, ver = llm.load_prompt("judge_qa.md")
    user = json.dumps({"question": q["question"], "expected_facts": q["facts"], "answer": answer}, indent=1)
    schema = {"type": "object", "properties": {"correct": {"type": "boolean"}, "reason": {"type": "string"}}}
    return llm.structured("judge", f"{ver}|{user}", prompt, user, "qa_judgement", schema, max_tokens=2000)


def citations_ok(q: dict, res: dict) -> bool:
    cited = set(re.findall(r"\b(?:DOC-[A-Z]+-[0-9A-Za-z-]+|WO-\d{5}|ALM-\d{5})\b", " ".join(re.findall(r"\[[^\]]+\]", res["answer"]))))
    if cited:
        known = {r["id"] for r in db.run("UNWIND $ids AS id MATCH (n:Node {id:id}) RETURN n.id AS id", ids=list(cited))}
        if cited - known:
            return False
    if q["expected_docs"]:
        return bool(cited & set(q["expected_docs"]))
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    qs = yaml.safe_load((ROOT / "eval" / "questions.yaml").read_text())["questions"]
    if a.only:
        keep = {int(x) for x in a.only.split(",")}
        qs = [q for q in qs if q["id"] in keep]
    stats0 = httpx.get(f"{a.api}/stats", timeout=30).json()["cypher_guard"]

    def one(q):
        t0 = time.time()
        res = ask(a.api, q["question"])
        j = judge(q, res["answer"]) if res["answer"] else {"correct": False, "reason": f"no answer ({res['error']})"}
        print(f"[{q['id']:>2}] {'OK ' if j['correct'] else 'BAD'} {q['question'][:70]}", flush=True)
        return {**{k: q[k] for k in ("id", "category", "question", "expected", "facts", "expected_docs")},
                "answer": res["answer"], "tools": res["tools"], "citations": [c["doc_id"] for c in res["citations"]],
                "graph_nodes": res["graph_nodes"], "error": res["error"], "correct": bool(j["correct"]),
                "judge_reason": j["reason"], "citations_ok": citations_ok(q, res), "seconds": round(time.time() - t0, 1)}

    with ThreadPoolExecutor(a.workers) as ex:
        results = sorted(ex.map(one, qs), key=lambda r: r["id"])
    stats1 = httpx.get(f"{a.api}/stats", timeout=30).json()["cypher_guard"]
    by_cat = defaultdict(lambda: {"n": 0, "correct": 0})
    for r in results:
        by_cat[r["category"]]["n"] += 1
        by_cat[r["category"]]["correct"] += r["correct"]
    n = len(results)
    summary = {"n": n, "correct": sum(r["correct"] for r in results), "accuracy": sum(r["correct"] for r in results) / n,
               "citation_accuracy": sum(r["citations_ok"] for r in results) / n, "by_category": dict(by_cat),
               "write_queries_executed": stats1["write_queries_executed"] - stats0["write_queries_executed"],
               "cypher_rejected": stats1["rejected"] - stats0["rejected"], "cypher_executed": stats1["executed"] - stats0["executed"],
               "mean_tool_calls": round(sum(len(r["tools"]) for r in results) / n, 2)}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "qa.json").write_text(json.dumps({"meta": {"date": time.strftime("%Y-%m-%d"), "model": config.llm_label(), "api": a.api},
                                                 "summary": summary, "results": results}, indent=1, ensure_ascii=False))
    write_report()
    print(json.dumps(summary, indent=1))
    print(llm.usage_report())


if __name__ == "__main__":
    main()
