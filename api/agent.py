"""Claude tool-use agent loop that streams SSE events: token, tool, graph, citations, done."""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

from kg import config

from . import tools

MAX_TOOL_CALLS = 8
GRAPH_CAP = 150
SYSTEM_PATH = Path(__file__).parent / "prompts" / "system.md"
CITE_RE = re.compile(r"\[((?:DOC-[A-Z]+-[0-9A-Za-z-]+|WO-\d{5}|ALM-\d{5})(?:\s*,\s*(?:DOC-[A-Z]+-[0-9A-Za-z-]+|WO-\d{5}|ALM-\d{5}))*)\]")

_client = None


def client():
    global _client
    if _client is None:
        import anthropic
        if config.provider() == "bedrock":
            _client = anthropic.AsyncAnthropicBedrock(aws_region=config.AWS_REGION)
        else:
            _client = anthropic.AsyncAnthropic()
    return _client


def system_prompt() -> str:
    text = SYSTEM_PATH.read_text()
    return text.split("\n", 1)[1] if text.startswith("version:") else text


def cited_ids(text: str) -> list[str]:
    out = []
    for m in CITE_RE.finditer(text):
        out += [x.strip() for x in m.group(1).split(",")]
    return list(dict.fromkeys(out))


def ev(event: str, data) -> dict:
    return {"event": event, "data": json.dumps(data, default=str)}


async def run_tool(name: str, args: dict) -> tools.ToolResult:
    return await asyncio.to_thread(tools.call, name, dict(args))


async def chat(messages: list[dict], trace: list | None = None) -> AsyncIterator[dict]:
    """Yield SSE event dicts. `trace` (optional) collects tool calls for evaluation."""
    if not config.llm_enabled():
        async for e in offline_chat(messages):
            yield e
        return
    history = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("content")]
    touched: list[str] = []
    cands: dict[tuple, dict] = {}
    answer = ""
    n_calls = 0
    for _ in range(MAX_TOOL_CALLS + 2):
        async with client().messages.stream(model=config.model_id(), max_tokens=8000, system=system_prompt(),
                                            tools=tools.tool_specs(), messages=history,
                                            output_config={"effort": "medium"}) as stream:
            async for e in stream:
                if e.type == "content_block_delta" and e.delta.type == "text_delta":
                    answer += e.delta.text
                    yield ev("token", {"text": e.delta.text})
            msg = await stream.get_final_message()
        history.append({"role": "assistant", "content": msg.content})
        uses = [b for b in msg.content if b.type == "tool_use"]
        if msg.stop_reason != "tool_use" or not uses:
            break
        results = []
        for u in uses:
            n_calls += 1
            yield ev("tool", {"name": u.name, "args": u.input})
            if n_calls > MAX_TOOL_CALLS:
                content, is_err = f"Tool budget of {MAX_TOOL_CALLS} calls per turn is used up. Answer now with what you have.", True
            else:
                try:
                    r = await run_tool(u.name, u.input)
                    touched += list(r.node_ids)
                    for c in r.citations:
                        cands.setdefault((c["doc_id"], c.get("chunk_id")), c)
                    content, is_err = json.dumps(r.data, default=str)[:30000], "error" in r.data if isinstance(r.data, dict) else False
                except Exception as exc:  # noqa: BLE001
                    content, is_err = f"{type(exc).__name__}: {exc}", True
            if trace is not None:
                trace.append({"name": u.name, "args": u.input, "error": is_err})
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": content, "is_error": is_err})
        history.append({"role": "user", "content": results})
        if answer and not answer.endswith("\n"):
            answer += "\n\n"
            yield ev("token", {"text": "\n\n"})

    cited = cited_ids(answer)
    citations = []
    for cid in cited:
        hits = [c for (d, _), c in cands.items() if d == cid]
        citations += hits[:1] or [{"doc_id": cid, "title": cid, "chunk_id": None, "snippet": "", "page": None}]
    mentioned = [i for i in tools.ID_RE.findall(answer)]
    for c in cited:  # DOC-IR-0042 -> INC-0042 so the incident node is drawn
        if c.startswith("DOC-IR-"):
            mentioned.append("INC-" + c[-4:])
    order = list(dict.fromkeys(mentioned + touched))
    graph = await asyncio.to_thread(tools.subgraph, order, GRAPH_CAP)
    yield ev("graph", graph)
    yield ev("citations", citations)
    yield ev("done", {"tool_calls": n_calls})


async def offline_chat(messages: list[dict]) -> AsyncIterator[dict]:
    """No LLM configured: resolve entities + semantic search, and list what was found."""
    q = messages[-1]["content"]
    yield ev("tool", {"name": "find_entities", "args": {"text": q}})
    ents = await run_tool("find_entities", {"text": q})
    yield ev("tool", {"name": "vector_search", "args": {"query": q, "k": 5}})
    vs = await run_tool("vector_search", {"query": q, "k": 5})
    lines = ["_Offline mode (no LLM configured): showing matching entities and passages, not a generated answer._", ""]
    if ents.data["entities"]:
        lines += ["**Entities:** " + ", ".join(f"{e['id']} ({e['label']})" for e in ents.data["entities"])]
    for c in vs.data["chunks"]:
        lines.append(f"- {c['text'][:160].strip()}… [{c['doc_id']}]")
    text = "\n".join(lines)
    yield ev("token", {"text": text})
    graph = await asyncio.to_thread(tools.subgraph, list(ents.node_ids | vs.node_ids), GRAPH_CAP)
    yield ev("graph", graph)
    yield ev("citations", vs.citations)
    yield ev("done", {"tool_calls": 2})
