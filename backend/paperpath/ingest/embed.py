"""Chunk embeddings (PLAN §4.3, docs/phases/M1.md W4; Q1: fastembed by default).

* `vec_chunks` is float[384]. Backends are 384-d models:
    fastembed  BAAI/bge-small-en-v1.5 (default; weights in <home>/cache/models, ≈ 130 MB on first use)
    ollama     all-minilm (local Ollama; no download by PaperPath)
    off        no vectors; chunks stay keyword-searchable (FTS5)
* `embed_models` records which model produced the vectors. Switching models marks the old row
  inactive and queues a re-embed job, so vectors from two models never mix in one search.
* Embedding runs in a worker thread (onnxruntime releases the GIL), never inside a DB write lock.
"""

from __future__ import annotations

import logging
import sqlite3
import struct
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)

DIM = 384
BACKENDS = ("fastembed", "ollama", "off")
MODEL_NAMES = {"fastembed": "fastembed:BAAI/bge-small-en-v1.5", "ollama": "ollama:all-minilm"}


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class FastEmbedder:
    dim = DIM

    def __init__(self, cache_dir: Path) -> None:
        self.name = MODEL_NAMES["fastembed"]
        self.cache_dir = cache_dir
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            from fastembed import TextEmbedding

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._model = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(self.cache_dir))
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [v.tolist() for v in self._load().embed(list(texts), batch_size=32)]


class OllamaEmbedder:
    dim = DIM

    def __init__(self, base_url: str = "http://localhost:11434") -> None:
        self.name = MODEL_NAMES["ollama"]
        self.base_url = base_url.rstrip("/")

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        import httpx

        r = httpx.post(
            f"{self.base_url}/api/embed", json={"model": "all-minilm", "input": list(texts)}, timeout=120
        )
        r.raise_for_status()
        vecs = r.json()["embeddings"]
        if vecs and len(vecs[0]) != DIM:
            raise RuntimeError(f"all-minilm returned {len(vecs[0])}-d vectors, expected {DIM}")
        return [list(map(float, v)) for v in vecs]


class FakeEmbedder:
    """Deterministic hashing embedder for tests (bag of words into 384 buckets, L2-normalised)."""

    dim = DIM
    name = "fake:hash-384"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        import hashlib
        import math

        out = []
        for t in texts:
            v = [0.0] * DIM
            for w in t.lower().split():
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


def make_embedder(backend: str, home: Path) -> Embedder | None:
    if backend == "off":
        return None
    if backend == "ollama":
        return OllamaEmbedder()
    if backend == "fake":
        return FakeEmbedder()
    return FastEmbedder(home / "cache" / "models")


def pack(v: Sequence[float]) -> bytes:
    return struct.pack(f"{len(v)}f", *v)


def active_model(c: sqlite3.Connection) -> str | None:
    r = c.execute("SELECT name FROM embed_models WHERE is_active = 1").fetchone()
    return str(r[0]) if r else None


def activate(c: sqlite3.Connection, name: str, dim: int = DIM) -> bool:
    """Make `name` the active model. Returns True if this changed the active model (→ re-embed needed)."""
    cur = active_model(c)
    if cur == name:
        return False
    now = datetime.now(UTC).isoformat(timespec="seconds")
    c.execute("UPDATE embed_models SET is_active = 0 WHERE is_active = 1")
    c.execute(
        "INSERT INTO embed_models(name, dim, table_suffix, is_active, created_at) VALUES (?,?,?,1,?) "
        "ON CONFLICT(name) DO UPDATE SET is_active = 1",
        (name, dim, "chunks_" + "".join(ch if ch.isalnum() else "_" for ch in name)[:40], now),
    )
    return cur is not None


def store(
    c: sqlite3.Connection, paper_file_id: int, ids: Sequence[int], vecs: Sequence[Sequence[float]]
) -> None:
    c.execute(
        "DELETE FROM vec_chunks WHERE paper_file_n = ? AND rowid IN (SELECT id FROM chunks WHERE paper_file_id = ?)",
        (paper_file_id, paper_file_id),
    )
    c.executemany(
        "INSERT INTO vec_chunks(rowid, embedding, paper_file_n) VALUES (?,?,?)",
        [(i, pack(v), paper_file_id) for i, v in zip(ids, vecs, strict=True)],
    )
