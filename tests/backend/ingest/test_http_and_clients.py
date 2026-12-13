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
    big = BIG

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
    # the build log and messages give the service's own wait, not "a few minutes" (seen live)
    from paperpath.ingest.http import unreachable_message, when_to_retry
    from paperpath.pathbuilder.pipeline import _explain

    assert when_to_retry(e.value) == "in about 19 hours"
    assert "in about 19 hours" in unreachable_message("OpenAlex", e.value)
    log = _explain("seeds", e.value)
    assert "api.openalex.org" in log and "daily limit" in log and "in about 19 hours" in log
    assert when_to_retry(HttpError(429, "https://api.openalex.org/works", "", 30.0)) == "in a few minutes"
    assert (
        when_to_retry(HttpError(429, "https://api.openalex.org/works", "", 3000.0)) == "in about 50 minutes"
    )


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


async def test_requests_with_different_credentials_share_one_cache_entry_without_the_secret(dbfile, tmp_path):
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, json={"data": [{"paperId": "abc"}]})

    creds = {"c": Credentials()}
    cache = CacheStore(dbfile, tmp_path / "spill")
    h = ScholarlyHttp(lambda: creds["c"], cache, transport=httpx.MockTransport(handler))
    url = f"https://{S2_HOST}/graph/v1/paper/search"
    first = await h.get_json(url, {"query": "roi", "limit": 5})
    creds["c"] = Credentials(s2_api_key="SECRETKEY")
    second = await h.get_json(url, {"limit": 5, "query": "roi"})  # same query, params in another order
    await h.aclose()
    assert first == second and len(calls) == 1 and h.stats["cache_hits"] == 1
    with sqlite3.connect(dbfile) as c:
        rows = c.execute("SELECT key, source, body_json FROM http_cache").fetchall()
    assert len(rows) == 1
    key, source, body = rows[0]
    assert key == cache_key("GET", url, {"query": "roi", "limit": 5}, None) and source == S2_HOST
    assert "SECRETKEY" not in key + source + body
    assert cache_key("GET", url, {"query": "roi"}, None) == cache_key("get", url, {"query": "roi"}, None)
    assert cache_key("GET", url, {"query": "roi"}, None) != cache_key("GET", url, {"query": "rois"}, None)


async def test_expired_cache_entries_are_refetched(dbfile, tmp_path):
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        return httpx.Response(200, json={"v": n["i"]})

    cache = CacheStore(dbfile, tmp_path / "spill")
    h, _ = make(handler, cache=cache)
    url = "https://api.openalex.org/works"
    assert await h.get_json(url, {"q": 1}, ttl_s=3600) == {"v": 1}
    assert await h.get_json(url, {"q": 1}, ttl_s=3600) == {"v": 1}  # fresh: served from the cache
    with sqlite3.connect(dbfile) as c:  # an hour and a bit later
        c.execute("UPDATE http_cache SET expires_at = '2000-01-01T00:00:00+00:00'")
    assert await h.get_json(url, {"q": 1}, ttl_s=3600) == {"v": 2}
    assert await h.get_json(url, {"q": 1}, ttl_s=3600) == {"v": 2}  # and the new answer is cached again
    assert n["i"] == 2
    with sqlite3.connect(dbfile) as c:
        assert c.execute("SELECT count(*) FROM http_cache").fetchone()[0] == 1  # replaced, not duplicated
    await h.aclose()


BIG = {"data": ["x" * 1000] * 400}  # > 256 KB: spilled to a file


async def test_a_missing_spill_file_is_a_cache_miss(dbfile, tmp_path):
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        return httpx.Response(200, json=BIG)

    cache = CacheStore(dbfile, tmp_path / "spill")
    h, _ = make(handler, cache=cache)
    assert await h.get_json("https://api.openalex.org/works", {"q": 1}) == BIG
    (spilled,) = (tmp_path / "spill").iterdir()
    spilled.unlink()  # someone cleared ~/.paperpath/cache
    assert await h.get_json("https://api.openalex.org/works", {"q": 1}) == BIG
    assert n["i"] == 2 and spilled.exists()  # fetched again and re-spilled
    await h.aclose()


async def test_a_corrupt_spill_file_is_a_cache_miss(dbfile, tmp_path):
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        return httpx.Response(200, json=BIG)

    cache = CacheStore(dbfile, tmp_path / "spill")
    h, _ = make(handler, cache=cache)
    await h.get_json("https://api.openalex.org/works", {"q": 1})
    (spilled,) = (tmp_path / "spill").iterdir()
    spilled.write_text('{"data": ["xxx')  # truncated by a crash mid-write
    try:
        assert await h.get_json("https://api.openalex.org/works", {"q": 1}) == BIG
        assert n["i"] == 2
    finally:
        await h.aclose()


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


@pytest.fixture
def conn(dbfile):
    c = sqlite3.connect(dbfile, isolation_level=None)
    c.execute("PRAGMA foreign_keys = ON")
    yield c
    c.close()


def _paper(c, pid, cols="s2_id, openalex_id, arxiv_id, citation_count, abstract, year"):
    return c.execute(f"SELECT {cols} FROM papers WHERE id=?", (pid,)).fetchone()


def test_resolver_merges_across_sources(conn):
    c = conn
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
    assert _paper(c, a) == ("s2x", "W1", "1504.08083", 12, "abs", 2015)
    # found again by any of its ids, even with a different title spelling
    assert resolver.find(c, PaperRecord(title="whatever", arxiv_id="1504.08083")) == a
    assert resolver.find(c, PaperRecord(title="whatever", openalex_id="W1")) == a
    resolver.add_citation(c, b, a)  # self-citation: ignored
    assert c.execute("SELECT count(*) FROM citations").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("year", "same"), [(2013, False), (2014, True), (2015, True), (2016, True), (2017, False)]
)
def test_title_match_allows_one_year_either_way(conn, year, same):
    a = resolver.upsert(conn, PaperRecord(title="Fast R-CNN", year=2015))
    got = resolver.upsert(conn, PaperRecord(title="Fast  R-CNN!", year=year))
    assert (got == a) is same
    assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == (1 if same else 2)
    assert _paper(conn, a, "year")[0] == 2015  # a match never moves the known year


def test_title_match_picks_the_nearest_year(conn):
    # two rows for one title a year apart (e.g. preprint and proceedings, each created from its own id)
    now = "2026-01-01T00:00:00+00:00"
    for pid, year in ((1, 2015), (2, 2016)):
        conn.execute(
            "INSERT INTO papers(id, title, year, title_norm, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (pid, "Fast R-CNN", year, "fast r cnn", now, now),
        )
    assert resolver.find(conn, PaperRecord(title="Fast R-CNN", year=2015)) == 1
    assert resolver.find(conn, PaperRecord(title="Fast R-CNN", year=2016)) == 2
    assert resolver.find(conn, PaperRecord(title="Fast R-CNN", year=2017)) == 2
    assert resolver.find(conn, PaperRecord(title="Fast R-CNN", year=2014)) == 1
    assert resolver.find(conn, PaperRecord(title="Fast R-CNN")) is None  # no year: no title match


def test_an_id_owned_by_another_row_is_left_alone(conn):
    a = resolver.upsert(conn, PaperRecord(title="Fast R-CNN", year=2015, s2_id="s2a"))
    b = resolver.upsert(
        conn, PaperRecord(title="Fast R-CNN (journal version)", year=2016, arxiv_id="1504.08083")
    )
    assert a != b
    # a source says s2a's arXiv id is 1504.08083, which row b already owns: no UNIQUE clash, no re-pointing
    got = resolver.upsert(
        conn, PaperRecord(title="Fast R-CNN", year=2015, s2_id="s2a", arxiv_id="1504.08083", doi="10.1/x")
    )
    assert got == a
    assert _paper(conn, a, "s2_id, arxiv_id, doi") == ("s2a", None, "10.1/x")  # the free id was still filled
    assert _paper(conn, b, "s2_id, arxiv_id") == (None, "1504.08083")


def test_merging_fills_gaps_and_never_overwrites(conn):
    a = resolver.upsert(
        conn,
        PaperRecord(
            title="Fast R-CNN", year=2015, s2_id="s2a", abstract="first", citation_count=50, authors=["R. G."]
        ),
    )
    resolver.upsert(
        conn,
        PaperRecord(
            title="Fast R-CNN", year=2015, s2_id="s2-other", abstract="second", venue="ICCV",
            citation_count=40, authors=["Ross Girshick"], doi="10.1109/iccv.2015.169",
        ),
    )  # fmt: skip
    row = _paper(conn, a, "s2_id, abstract, venue, citation_count, authors_json, doi")
    assert row == ("s2a", "first", "ICCV", 50, json.dumps(["R. G."]), "10.1109/iccv.2015.169")
    resolver.upsert(conn, PaperRecord(title="Fast R-CNN", year=2015, citation_count=60))
    assert _paper(conn, a, "citation_count")[0] == 60  # counts: the larger, fresher one wins


def test_a_record_without_a_title_is_refused(conn):
    with pytest.raises(ValueError):
        resolver.upsert(conn, PaperRecord(title="", year=2015, s2_id="s2x"))
    assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 0


def test_citations_are_stored_once(conn):
    a = resolver.upsert(conn, PaperRecord(title="R-CNN", year=2014))
    d = resolver.upsert(conn, PaperRecord(title="Fast R-CNN", year=2015))
    resolver.add_citation(conn, d, a)
    resolver.add_citation(conn, d, a, influential=True)
    assert conn.execute("SELECT citing_id, cited_id, is_influential FROM citations").fetchall() == [
        (d, a, None)
    ]


async def test_an_openalex_key_goes_to_openalex_only_and_never_into_the_cache_or_errors(dbfile, tmp_path):
    """Keyless OpenAlex requests share a small daily budget with the whole network (seen live: builds stopped
    for 17 hours). A key is sent as api_key on OpenAlex requests only, a cached answer still serves after
    the key is added, and the key never reaches the cache or an error message."""
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path == "/fail":
            return httpx.Response(400, text=f"bad request {req.url}")  # a service echoing the url back
        return httpx.Response(200, json={"results": []})

    creds = {"c": Credentials()}
    cache = CacheStore(dbfile, tmp_path / "spill")
    h = ScholarlyHttp(lambda: creds["c"], cache, transport=httpx.MockTransport(handler))
    await h.get_json(f"https://{OPENALEX_HOST}/works", {"filter": "a"})
    assert "api_key" not in seen[-1].url.params
    creds["c"] = Credentials(openalex_api_key="OAKEY-SECRET-123")  # added in Preferences
    await h.get_json(f"https://{OPENALEX_HOST}/works", {"filter": "a"})
    assert len(seen) == 1  # the cached answer serves: the key is not part of the cache key
    await h.get_json(f"https://{OPENALEX_HOST}/works", {"filter": "b"})
    assert seen[-1].url.params["api_key"] == "OAKEY-SECRET-123"
    await h.get_json(f"https://{S2_HOST}/graph/v1/paper/search", {"query": "a"})
    assert "api_key" not in seen[-1].url.params and "OAKEY" not in str(seen[-1].url)  # never to another host
    with pytest.raises(HttpError) as e:
        await h.get_json(f"https://{OPENALEX_HOST}/fail", ttl_s=0)
    assert "OAKEY" not in str(e.value) and "api_key=***" in str(e.value)
    raw = dbfile.read_bytes() + (
        dbfile.with_name("t.db-wal").read_bytes() if dbfile.with_name("t.db-wal").exists() else b""
    )
    assert b"OAKEY" not in raw
    assert host_rate(OPENALEX_HOST, Credentials(openalex_api_key="k")) > host_rate(
        OPENALEX_HOST, Credentials()
    )
    await h.aclose()
