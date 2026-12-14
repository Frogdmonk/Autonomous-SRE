"""Local CPU embeddings via fastembed (384 dimensions, ADR-007)."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Protocol

EXPECTED_EMBEDDING_DIM = 384


class EmbedderProtocol(Protocol):
    model_name: str

    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]: ...


class FastEmbedder:
    """Thin wrapper over fastembed.TextEmbedding enforcing 384-dim vectors."""

    def __init__(
        self,
        model_name: str | None = None,
        cache_dir: str | None = None,
    ) -> None:
        self.model_name = model_name or os.environ.get("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
        self.cache_dir = cache_dir or os.environ.get("EMBEDDING_CACHE_DIR", ".models")
        self._model = None

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding

            os.makedirs(self.cache_dir, exist_ok=True)
            self._model = TextEmbedding(
                model_name=self.model_name,
                cache_dir=self.cache_dir,
            )
        return self._model

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        raw = list(model.passage_embed(texts))
        vectors = [[float(x) for x in vec] for vec in raw]
        for vec in vectors:
            if len(vec) != EXPECTED_EMBEDDING_DIM:
                raise ValueError(
                    f"Embedding dimension mismatch: got {len(vec)}, expected "
                    f"{EXPECTED_EMBEDDING_DIM}"
                )
        return vectors

    def embed_query(self, query: str) -> list[float]:
        if not query or not query.strip():
            raise ValueError("Query text must not be empty")
        model = self._load()
        raw = list(model.query_embed([query.strip()]))
        vec = [float(x) for x in raw[0]]
        if len(vec) != EXPECTED_EMBEDDING_DIM:
            raise ValueError(
                f"Embedding dimension mismatch: got {len(vec)}, expected {EXPECTED_EMBEDDING_DIM}"
            )
        return vec


@lru_cache(maxsize=2)
def get_embedder(model_name: str | None = None, cache_dir: str | None = None) -> FastEmbedder:
    return FastEmbedder(model_name=model_name, cache_dir=cache_dir)
