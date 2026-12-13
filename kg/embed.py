"""Local sentence-transformers embeddings (BAAI/bge-small-en-v1.5, 384-d)."""
from __future__ import annotations

from functools import lru_cache

from . import config

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache(maxsize=1)
def model():
    import os
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(config.EMBED_MODEL)


def passages(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    return model().encode(texts, normalize_embeddings=True, batch_size=32).tolist()


def query(text: str) -> list[float]:
    return model().encode([QUERY_PREFIX + text], normalize_embeddings=True)[0].tolist()
