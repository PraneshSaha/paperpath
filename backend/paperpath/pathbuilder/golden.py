"""Golden-path fixtures (M3 W7): record a live build's network traffic and vectors, replay it offline.

A fixture is gzipped JSON at `tests/backend/fixtures/golden_paths/<slug>.json.gz`:
  {"topic", "today", "responses": {"GET <url>": [status, body]}, "vectors": {sha1(text): b64 float16},
   "summary": BuildResult.summary(), "checks": [[name, ok, detail]]}

Recording goes through a transport that keeps every response (404s too: "landmark not found" is part
of the build), and an embedder that keeps every vector. Replaying serves those and refuses anything
else, so a change that sends a new request fails loudly instead of quietly reaching the network.
Steps 2–5 and 7 only: the model steps (intent, concepts, pedagogy) are not part of the golden eval.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import numpy as np

from paperpath.ingest.embed import DIM, Embedder
from paperpath.ingest.records import title_norm
from paperpath.pathbuilder.builder import BuildResult, build
from paperpath.pathbuilder.checks import run_checks
from paperpath.pathbuilder.select import MIN_RELEVANCE_CALIBRATED
from paperpath.pathbuilder.topicspec import TopicSpec, load_topicspec

TOPICS = ("rcnn", "diffusion", "gnn", "rlhf", "nerf")
SPEC_DIR = Path(__file__).resolve().parent.parent / "spikes" / "topics"


# OpenAlex fields added to `select` after the fixtures were recorded (2026-12-12: type and biblio, for
# surveys; locations, for venues). Replay drops them from the key, so the frozen answers still match; they just lack the fields.
LATER_FIELDS = (",type,biblio,locations", ",type,biblio")


def _req_key(request: httpx.Request, *, legacy: bool = False) -> str:
    """Method + URL with sorted query params, minus the contact email (never stored)."""
    u = urlsplit(str(request.url))
    q = sorted((k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k != "mailto")
    if legacy:
        q = [(k, _drop_later(v) if k == "select" else v) for k, v in q]
    return f"{request.method} {urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ''))}"


def _drop_later(select: str) -> str:
    for f in LATER_FIELDS:
        select = select.replace(f, "")
    return select


class RecordingTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.inner = httpx.AsyncHTTPTransport()
        self.responses: dict[str, list[Any]] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        r = await self.inner.handle_async_request(request)
        body = await r.aread()
        if r.status_code != 429 and r.status_code < 500:  # transient failures are retried, not kept
            self.responses[_req_key(request)] = [r.status_code, body.decode("utf-8", "replace")]
        # the body is already decoded: drop the encoding headers so httpx doesn't decode it twice
        headers = [
            (k, v)
            for k, v in r.headers.items()
            if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
        ]
        return httpx.Response(r.status_code, headers=headers, content=body, request=request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class NetworkRefused(RuntimeError):
    pass


class ReplayTransport(httpx.AsyncBaseTransport):
    def __init__(self, responses: dict[str, list[Any]]) -> None:
        self.responses = responses
        self.served = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        hit = self.responses.get(_req_key(request)) or self.responses.get(_req_key(request, legacy=True))
        if hit is None:
            raise NetworkRefused(f"not in the golden fixture (network refused): {_req_key(request)[:200]}")
        self.served += 1
        return httpx.Response(
            hit[0], content=hit[1].encode(), headers={"content-type": "application/json"}, request=request
        )


def _vkey(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


def _pack(v: Sequence[float]) -> str:
    return base64.b64encode(np.asarray(v, dtype=np.float16).tobytes()).decode()


def _unpack(s: str) -> list[float]:
    return np.frombuffer(base64.b64decode(s), dtype=np.float16).astype(np.float32).tolist()


class RecordingEmbedder:
    """Wraps a real embedder; returns the float16-rounded vectors so record and replay agree exactly."""

    dim = DIM

    def __init__(self, inner: Embedder) -> None:
        self.inner, self.name = inner, inner.name
        self.vectors: dict[str, str] = {}

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for t, v in zip(texts, self.inner.embed(texts), strict=True):
            self.vectors[_vkey(t)] = _pack(v)
            out.append(_unpack(self.vectors[_vkey(t)]))
        return out


class FrozenEmbedder:
    dim = DIM

    def __init__(self, vectors: dict[str, str], name: str = "fastembed:BAAI/bge-small-en-v1.5") -> None:
        self.vectors, self.name = vectors, name

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        missing = [t for t in texts if _vkey(t) not in self.vectors]
        if missing:
            raise NetworkRefused(f"no frozen vector for {missing[0][:80]!r}")
        return [_unpack(self.vectors[_vkey(t)]) for t in texts]


async def _run(
    spec: TopicSpec, transport: httpx.AsyncBaseTransport, embedder: Embedder, today: date
) -> BuildResult:
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import ScholarlyHttp
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.pathbuilder.source import make_scholar

    async def no_sleep(_: float) -> None:
        return None

    http = ScholarlyHttp(transport=transport, sleep=no_sleep)
    try:
        # always the keyless OpenAlex route: goldens must not depend on whose keys are set
        return await build(
            spec, make_scholar(None, OpenAlex(http), embedder, s2_key=False), Arxiv(http), today=today
        )
    finally:
        await http.aclose()


def invariants(res: BuildResult, today: date) -> list[tuple[str, bool, str]]:
    """The M0 checks plus the M3 golden invariants."""
    out = run_checks(res, today)
    pool, o = res.pool, res.ordered
    anchors_kept = [a for a in pool.anchors if a in res.selected]
    out.append(
        ("anchors kept", len(anchors_kept) == len(pool.anchors), f"{len(anchors_kept)}/{len(pool.anchors)}")
    )
    years = [pool.cands[k].rec.year or 9999 for k in o.spine]
    first_anchor = min((pool.cands[a].rec.year or 9999 for a in pool.anchors), default=9999)
    out.append(
        (
            "starts at a foundational paper",
            bool(years) and years[0] <= first_anchor,
            f"spine starts {years[:1]}, first anchor {first_anchor}",
        )
    )
    out.append(
        ("every stage has papers", all(len(s) >= 1 for s in o.stages), f"{[len(s) for s in o.stages]}")
    )
    off = [
        pool.cands[k].rec.title
        for k in o.spine
        if k not in pool.anchors and pool.cands[k].scores.get("relevance", 1.0) < MIN_RELEVANCE_CALIBRATED
    ]
    out.append(("no off-topic paper on the spine", not off, f"off-topic: {off}" if off else "none"))
    from paperpath.pathbuilder.surveys import is_survey

    sv = [pool.cands[k].rec.title for k in o.spine if is_survey(pool.cands[k].rec)]
    out.append(("no survey on the spine", not sv, f"surveys: {sv}" if sv else "none"))
    return out


async def record(topic: str, out_dir: Path, models_dir: Path, today: date | None = None) -> dict[str, Any]:
    from paperpath.ingest.embed import FastEmbedder

    spec = load_topicspec(SPEC_DIR / f"{topic}.yaml")
    today = today or date.today()
    tr, emb = RecordingTransport(), RecordingEmbedder(FastEmbedder(models_dir))
    await _run(spec, tr, emb, today)
    fx: dict[str, Any] = {
        "topic": topic,
        "today": today.isoformat(),
        "responses": tr.responses,
        "vectors": emb.vectors,
    }
    # the summary comes from a replay, so the fixture is self-consistent by construction
    res = await _run(spec, ReplayTransport(tr.responses), FrozenEmbedder(emb.vectors), today)
    fx["summary"] = res.summary()
    fx["checks"] = [list(c) for c in invariants(res, today)]
    out_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_dir / f"{topic}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(fx, f, sort_keys=True)
    return fx


def load(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data: dict[str, Any] = json.load(f)
    return data


async def replay(fx: dict[str, Any]) -> tuple[BuildResult, list[tuple[str, bool, str]]]:
    spec = load_topicspec(SPEC_DIR / f"{fx['topic']}.yaml")
    today = date.fromisoformat(fx["today"])
    res = await _run(spec, ReplayTransport(fx["responses"]), FrozenEmbedder(fx["vectors"]), today)
    return res, invariants(res, today)


def spine_titles(summary: dict[str, Any]) -> list[str]:
    return [title_norm(s["title"]) for s in summary["spine"]]


__all__ = ["TOPICS", "NetworkRefused", "invariants", "load", "record", "replay", "spine_titles"]
