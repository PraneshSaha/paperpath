from __future__ import annotations

import json
import sqlite3

import httpx
import pytest

from paperpath.db.migrate import migrate
from paperpath.ingest import resolver
from paperpath.ingest.arxiv import parse_feed
from paperpath.ingest.http import (
    OPENALEX_HOST,
    S2_HOST,
    CacheStore,
    Credentials,
    HttpError,
    ScholarlyHttp,
    TokenBucket,
    cache_key,
    host_rate,
)
from paperpath.ingest.records import PaperRecord, norm_arxiv, norm_doi, title_norm
from paperpath.ingest.s2 import S2


@pytest.fixture
def dbfile(tmp_path):
    from paperpath.db.connect import open_connection

    p = tmp_path / "t.db"
    c = open_connection(p)
    migrate(c, p)
    c.close()
    return p


NO_CREDS = Credentials()


def make(handler, creds=NO_CREDS, cache=None):
    sleeps: list[float] = []

    async def fake_sleep(s):
        sleeps.append(s)

    h = ScholarlyHttp(lambda: creds, cache, transport=httpx.MockTransport(handler), sleep=fake_sleep)
    return h, sleeps


async def test_credentials_applied_per_request_and_never_cached(dbfile, tmp_path):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"data": []})

    creds = {"c": Credentials()}
    cache = CacheStore(dbfile, tmp_path / "spill")
    h = ScholarlyHttp(lambda: creds["c"], cache, transport=httpx.MockTransport(handler))
    await h.get_json(f"https://{S2_HOST}/graph/v1/paper/search", {"query": "a"})
    assert "x-api-key" not in seen[-1].headers
    creds["c"] = Credentials(
        s2_api_key="SECRETKEY", openalex_email="me@example.org"
    )  # changed in Preferences
    await h.get_json(f"https://{S2_HOST}/graph/v1/paper/search", {"query": "b"})
    assert seen[-1].headers["x-api-key"] == "SECRETKEY"
    await h.get_json(f"https://{OPENALEX_HOST}/works", {"filter": "x"})
    assert seen[-1].url.params["mailto"] == "me@example.org"
    raw = dbfile.read_bytes() + (
        dbfile.with_name("t.db-wal").read_bytes() if dbfile.with_name("t.db-wal").exists() else b""
    )
    assert b"SECRETKEY" not in raw and b"me@example.org" not in raw
    await h.aclose()


async def test_cache_hit_and_spill(dbfile, tmp_path):
    calls = []
    big = {"data": ["x" * 1000] * 400}

    def handler(req):
        calls.append(req)
        return httpx.Response(200, json=big)

    cache = CacheStore(dbfile, tmp_path / "spill")
    h, _ = make(handler, cache=cache)
    a = await h.get_json("https://api.openalex.org/works", {"q": 1})
    b = await h.get_json("https://api.openalex.org/works", {"q": 1})
    assert a == b == big and len(calls) == 1 and h.stats["cache_hits"] == 1
    assert list((tmp_path / "spill").iterdir())  # >256 KB spilled to a file


async def test_retry_on_429_with_retry_after_then_success():
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        if n["i"] < 3:
            return httpx.Response(429, headers={"retry-after": "2"}, text="slow down")
        return httpx.Response(200, json={"ok": 1})

    h, sleeps = make(handler)
    assert await h.get_json("https://example.org/x", ttl_s=0) == {"ok": 1}
    assert len(sleeps) == 2 and all(2 <= s <= 2.5 for s in sleeps)


async def test_a_retry_after_of_hours_fails_now_instead_of_sleeping():
    """OpenAlex's keyless daily budget answers "retry in ~19 h": waiting would hold the job worker that long."""
    from paperpath.ingest.http import HttpError

    def handler(req):
        return httpx.Response(429, headers={"retry-after": "69743"}, text="daily budget used")

    h, sleeps = make(handler)
    with pytest.raises(HttpError) as e:
        await h.get_json("https://api.openalex.org/works", ttl_s=0)
    assert e.value.status == 429 and sleeps == []


async def test_429_gets_a_longer_budget_and_reports_retries():
    """Keyless S2 429s are waited out longer than 5xx errors, and the job log hears about it."""
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        return httpx.Response(429 if n["i"] <= 7 else 200, json={"ok": 1})

    h, sleeps = make(handler)
    notes: list[str] = []
    h.on_retry = notes.append
    assert await h.get_json("https://api.semanticscholar.org/graph/v1/x", ttl_s=0) == {"ok": 1}
    assert len(sleeps) == 7 and max(sleeps) <= 75
    assert len(notes) == 6 and notes[0].startswith("Semantic Scholar rate-limited; retrying in")

    h, sleeps = make(lambda req: httpx.Response(503))
    with pytest.raises(HttpError) as e:
        await h.get_json("https://example.org/x", ttl_s=0)
    assert e.value.status == 503 and len(sleeps) == h.max_retries == 5

    h, sleeps = make(lambda req: httpx.Response(429))
    with pytest.raises(HttpError) as e:
        await h.get_json("https://api.semanticscholar.org/graph/v1/x", ttl_s=0)
    assert e.value.host == "api.semanticscholar.org" and len(sleeps) == h.max_rate_limit_retries


async def test_4xx_not_retried():
    h, sleeps = make(lambda req: httpx.Response(404, text="nope"))
    with pytest.raises(HttpError) as e:
        await h.get_json("https://example.org/x", ttl_s=0)
    assert e.value.status == 404 and sleeps == []


async def test_token_bucket_paces():
    t = {"now": 0.0}
    slept = []
    import asyncio

    real_sleep = asyncio.sleep

    async def fake_sleep(s):
        slept.append(s)
        t["now"] += s
        await real_sleep(0)

    b = TokenBucket(rate=1 / 3, clock=lambda: t["now"])
    import paperpath.ingest.http as mod

    orig = mod.asyncio.sleep
    mod.asyncio.sleep = fake_sleep
    try:
        for _ in range(3):
            await b.acquire()
    finally:
        mod.asyncio.sleep = orig
    assert round(t["now"]) == 6  # 3 requests at 1 per 3 s: 0, 3, 6


def test_rates_follow_credentials():
    assert host_rate(S2_HOST, Credentials(s2_api_key="k")) > host_rate(S2_HOST, Credentials())
    assert host_rate(OPENALEX_HOST, Credentials(openalex_email="a@b.c")) > host_rate(
        OPENALEX_HOST, Credentials()
    )
    assert host_rate("export.arxiv.org", Credentials()) == pytest.approx(1 / 3)


def test_cache_key_ignores_credentials():
    assert cache_key("GET", "u", {"a": 1}, None) == cache_key("get", "u", {"a": 1}, None)


def test_normalisers():
    assert title_norm("Fast R-CNN: Towards  Real-Time!") == "fast r cnn towards real time"
    assert norm_arxiv("http://arxiv.org/abs/1504.08083v2") == "1504.08083"
    assert norm_doi("https://doi.org/10.1109/ICCV.2015.169") == "10.1109/iccv.2015.169"


async def test_s2_batch_parses_records():
    payload = [
        {
            "paperId": "abc",
            "title": "Fast R-CNN",
            "year": 2015,
            "externalIds": {"ArXiv": "1504.08083"},
            "authors": [{"name": "Ross Girshick"}],
            "citationCount": 30000,
            "references": [{"paperId": "r1"}, {"paperId": None}],
        },
        None,
    ]
    h, _ = make(lambda req: httpx.Response(200, json=payload))
    recs = await S2(h).batch(["ARXIV:1504.08083", "missing"])
    assert len(recs) == 1 and recs[0].arxiv_id == "1504.08083" and recs[0].references == ["r1"]


def test_arxiv_feed():
    xml = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>
      <id>http://arxiv.org/abs/1311.2524v5</id><published>2013-11-11T00:00:00Z</published>
      <title>Rich feature hierarchies for accurate object
        detection</title><summary>abs</summary><author><name>Ross Girshick</name></author>
      <link title="pdf" href="http://arxiv.org/pdf/1311.2524v5"/></entry></feed>"""
    (r,) = parse_feed(xml)
    assert r.arxiv_id == "1311.2524" and r.year == 2013 and r.title.startswith("Rich feature hierarchies for")


def test_resolver_merges_across_sources(dbfile):
    c = sqlite3.connect(dbfile, isolation_level=None)
    c.execute("PRAGMA foreign_keys = ON")
    a = resolver.upsert(c, PaperRecord(title="Fast R-CNN", year=2015, s2_id="s2x", citation_count=10))
    b = resolver.upsert(
        c,
        PaperRecord(
            title="Fast R-CNN.",
            year=2015,
            openalex_id="W1",
            arxiv_id="1504.08083",
            citation_count=12,
            abstract="abs",
        ),
    )
    assert a == b
    row = c.execute(
        "SELECT s2_id, openalex_id, arxiv_id, citation_count, abstract FROM papers WHERE id=?", (a,)
    ).fetchone()
    assert row == ("s2x", "W1", "1504.08083", 12, "abs")
    d = resolver.upsert(
        c, PaperRecord(title="Fast R-CNN", year=2019, s2_id="other")
    )  # different year → new paper
    assert d != a
    resolver.add_citation(c, d, a)
    resolver.add_citation(c, d, a)
    resolver.add_citation(c, a, a)
    assert c.execute("SELECT count(*) FROM citations").fetchone()[0] == 1
    json.dumps(row)
