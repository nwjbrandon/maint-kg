"""Thin wrapper around the Anthropic SDK: structured output via forced tool use,
an on-disk response cache, and per-stage token accounting."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import config

USAGE: dict[str, dict[str, int]] = defaultdict(lambda: {"calls": 0, "cached": 0, "input_tokens": 0, "output_tokens": 0})
_client = None


def client():
    global _client
    if _client is None:
        import anthropic
        if config.provider() == "bedrock":
            _client = anthropic.AnthropicBedrock(aws_region=config.AWS_REGION)
        elif config.provider() == "anthropic":
            _client = anthropic.Anthropic()
        else:
            raise RuntimeError("LLM disabled (offline mode): set ANTHROPIC_API_KEY or AWS credentials")
    return _client


def load_prompt(name: str) -> tuple[str, str]:
    """Return (text, version). Prompt files start with a `version: X` line."""
    text = (config.PROMPTS / name).read_text()
    first, _, rest = text.partition("\n")
    version = first.split(":", 1)[1].strip() if first.startswith("version:") else "0"
    return rest.strip(), f"{name}@{version}"


def _cache_path(stage: str, key: str) -> Path:
    p = config.CACHE / "llm" / stage / f"{key}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def strict_schema(schema: dict) -> dict:
    """Structured outputs need additionalProperties:false and every property required on each object."""
    s = dict(schema)
    if s.get("type") == "object":
        s["additionalProperties"] = False
        props = {k: strict_schema(v) for k, v in s.get("properties", {}).items()}
        s["properties"] = props
        s["required"] = list(props)
    if s.get("type") == "array" and "items" in s:
        s["items"] = strict_schema(s["items"])
    return s


def structured(stage: str, cache_key: str, system: str, user: str, tool_name: str,
               schema: dict, max_tokens: int = 8000) -> dict[str, Any]:
    """JSON output constrained to `schema` (structured outputs); cached on (stage, cache_key).
    `tool_name` only namespaces the cache. Forced tool_choice is not used: Sonnet 5.5 rejects it."""
    key = hashlib.sha256(f"{cache_key}|{config.model_id()}|{tool_name}".encode()).hexdigest()[:24]
    path = _cache_path(stage, key)
    if path.exists():
        USAGE[stage]["cached"] += 1
        return json.loads(path.read_text())
    resp = client().messages.create(
        model=config.model_id(),
        max_tokens=max_tokens,
        system=system,
        output_config={"format": {"type": "json_schema", "schema": strict_schema(schema)}},
        messages=[{"role": "user", "content": user}],
    )
    track(stage, resp.usage)
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"{stage}: LLM stopped with {resp.stop_reason}")
    out = json.loads("".join(b.text for b in resp.content if b.type == "text"))
    path.write_text(json.dumps(out, indent=1))
    return out


def text(stage: str, cache_key: str, system: str, user: str, max_tokens: int = 1500) -> str:
    key = hashlib.sha256(f"{cache_key}|{config.model_id()}|text".encode()).hexdigest()[:24]
    path = _cache_path(stage, key)
    if path.exists():
        USAGE[stage]["cached"] += 1
        return json.loads(path.read_text())["text"]
    resp = client().messages.create(model=config.model_id(), max_tokens=max_tokens, system=system,
                                    messages=[{"role": "user", "content": user}])
    track(stage, resp.usage)
    out = "".join(b.text for b in resp.content if b.type == "text")
    path.write_text(json.dumps({"text": out}))
    return out


def track(stage: str, usage) -> None:
    """Count tokens for this process and append to data/processed/llm_usage.jsonl (cumulative log)."""
    import time
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "stage": stage, "model": config.model_id(),
           "input_tokens": getattr(usage, "input_tokens", 0) or 0, "output_tokens": getattr(usage, "output_tokens", 0) or 0}
    with open(config.PROCESSED / "llm_usage.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
    u = USAGE[stage]
    u["calls"] += 1
    u["input_tokens"] += getattr(usage, "input_tokens", 0) or 0
    u["output_tokens"] += getattr(usage, "output_tokens", 0) or 0


def usage_report() -> str:
    if not USAGE:
        return "LLM usage: no calls (offline mode or everything cached)."
    lines = [f"{'stage':12} {'calls':>6} {'cached':>7} {'in_tok':>9} {'out_tok':>9}"]
    tot = defaultdict(int)
    for stage, u in USAGE.items():
        lines.append(f"{stage:12} {u['calls']:>6} {u['cached']:>7} {u['input_tokens']:>9} {u['output_tokens']:>9}")
        for k, v in u.items():
            tot[k] += v
    lines.append(f"{'TOTAL':12} {tot['calls']:>6} {tot['cached']:>7} {tot['input_tokens']:>9} {tot['output_tokens']:>9}")
    return "\n".join(lines)
