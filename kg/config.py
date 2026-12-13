"""Paths and settings shared by the pipeline, the API and the eval scripts."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
GENERATED = DATA / "generated"
GROUND_TRUTH = DATA / "ground_truth"
CACHE = DATA / "cache"
REVIEW_QUEUE = DATA / "review_queue.jsonl"
PROMPTS = ROOT / "kg" / "prompts"

NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "maintkg-pilot")
LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-5-5")
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
RESOLVE_THRESHOLD = float(os.getenv("RESOLVE_THRESHOLD", "0.75"))


LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").lower()  # auto | anthropic | bedrock | offline
AWS_REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "ap-southeast-1"))
BEDROCK_MODEL = os.getenv("BEDROCK_MODEL", f"global.anthropic.{LLM_MODEL}")

_provider: str | None = None


def _aws_credentials_available() -> bool:
    try:
        import boto3
        return boto3.Session().get_credentials() is not None
    except Exception:  # noqa: BLE001
        return False


def provider() -> str:
    """Resolve which LLM backend to use: 'anthropic', 'bedrock' or 'offline'."""
    global _provider
    if _provider is None:
        p = LLM_PROVIDER
        if os.getenv("KG_OFFLINE", "0") == "1":
            p = "offline"
        elif p == "auto":
            p = "anthropic" if os.getenv("ANTHROPIC_API_KEY") else ("bedrock" if _aws_credentials_available() else "offline")
        _provider = p
    return _provider


def model_id() -> str:
    return BEDROCK_MODEL if provider() == "bedrock" else LLM_MODEL


def llm_enabled() -> bool:
    """False means every LLM step uses its deterministic offline fallback."""
    return provider() != "offline"


def llm_label() -> str:
    return f"{provider()}:{model_id()}" if llm_enabled() else "offline"
