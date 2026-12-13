"""Polite HTTP for scholarly APIs: per-host token buckets, retry/backoff, and a SQLite response cache.

* Rates: arXiv 1 request / 3 s; Semantic Scholar 1 rps with a key (its default key tier), 1 per 3 s keyless
  (shared pool); OpenAlex 10 rps when you've set a contact email (polite pool), else 3 rps.
* Credentials are read from Preferences at request time (`Credentials` callable), so a newly added S2 key
  or OpenAlex email applies without a restart. Neither is ever logged or written to the cache.
* Cache: `http_cache` keyed by sha256(method, url, params, body). JSON under 256 KB is stored inline,
  larger bodies go to `<home>/cache/http/<key>.json`. Only 2xx responses are cached.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

S2_HOST = "api.semanticscholar.org"
OPENALEX_HOST = "api.openalex.org"
ARXIV_HOST = "export.arxiv.org"
INLINE_LIMIT = 256 * 1024
USER_AGENT = "PaperPath/0.0 (open-source local paper-reading app)"


@dataclass(frozen=True)
class Credentials:
    s2_api_key: str | None = None
    openalex_email: str | None = None
    openalex_api_key: str | None = None  # a larger daily budget than the keyless one shared by the network


class TokenBucket:
    """Classic token bucket: `rate` tokens/s, up to `burst`. `acquire()` waits for a token."""

    def __init__(self, rate: float, burst: float = 1.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate, self.burst, self._clock = rate, burst, clock
        self._tokens = burst
        self._last = clock()
        self._lock = asyncio.Lock()

    def set_rate(self, rate: float) -> None:
        self.rate = rate

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = self._clock()
                self._tokens = min(self.burst, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                await asyncio.sleep((1 - self._tokens) / self.rate)


def host_rate(host: str, creds: Credentials) -> float:
    if host == ARXIV_HOST:
        return 1 / 3
    if host == S2_HOST:
        return 1.0 if creds.s2_api_key else 1 / 3
    if host == OPENALEX_HOST:
        return 10.0 if creds.openalex_email or creds.openalex_api_key else 3.0
    return 5.0


_HOST_NAMES = {S2_HOST: "Semantic Scholar", OPENALEX_HOST: "OpenAlex", ARXIV_HOST: "arXiv"}


MAX_RETRY_AFTER_S = 120.0  # a longer Retry-After fails the request instead of sleeping in a job


class HttpError(RuntimeError):
    def __init__(self, status: int, url: str, body: str = "", retry_after_s: float | None = None) -> None:
        body = re.sub(r"api_key=[^&\s\"']+", "api_key=***", body)  # never let a key reach a log or message
        super().__init__(f"HTTP {status} for {url}: {body[:200]}")
        self.status = status
        self.host = urlsplit(url).hostname or ""
        self.retry_after_s = retry_after_s  # how long the service asked us to wait, when it said


def when_to_retry(e: BaseException) -> str:
    """'in a few minutes', or the service's own wait when it gave a long one (seen live: OpenAlex's keyless
    daily budget ran out and asked for 59,743 s, while the log said "a few minutes")."""
    s = getattr(e, "retry_after_s", None)
    if not s or s < 15 * 60:
        return "in a few minutes"
    if s < 90 * 60:
        return f"in about {round(s / 60)} minutes"
    return f"in about {round(s / 3600)} hours"


def unreachable_message(source: str, e: BaseException) -> str:
    """A plain sentence for a failed call to an outside service. Never shows exception names."""
    status = getattr(e, "status", None)
    if status in (401, 403):
        return (
            f"{source} refused the request (it may be limiting requests from this computer). Try again later."
        )
    if status == 429:
        return f"{source} is limiting requests right now. Try again {when_to_retry(e)}."
    if isinstance(status, int) and status >= 500:
        return f"{source} is having trouble right now. Try again in a moment."
    if isinstance(e, HttpError):
        return f"{source} couldn't handle that request. Try again in a moment."
    return f"Couldn't reach {source}. Check your internet connection and try again."


class CacheStore:
    """http_cache table + spill directory. Uses its own connection: it's a cache, not domain data."""

    def __init__(self, db_path: Path, spill_dir: Path) -> None:
        self.db_path, self.spill_dir = db_path, spill_dir
        spill_dir.mkdir(parents=True, exist_ok=True)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, timeout=5)
        c.execute("PRAGMA busy_timeout = 5000")
        return c

    def get(self, key: str) -> Any | None:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self._conn() as c:
            row = c.execute(
                "SELECT body_json FROM http_cache WHERE key = ? AND expires_at > ?", (key, now)
            ).fetchone()
        if row is None:
            return None
        body = json.loads(row[0])
        if isinstance(body, dict) and "__spill__" in body:
            p = self.spill_dir / body["__spill__"]
            try:
                return json.loads(p.read_text())
            except (OSError, ValueError):  # missing, or cut short by a crash: a miss, refetched and rewritten
                return None
        return body

    def put(self, key: str, source: str, status: int, data: Any, ttl_s: int) -> None:
        raw = json.dumps(data, separators=(",", ":"))
        if len(raw) > INLINE_LIMIT:
            name = f"{key}.json"
            tmp = self.spill_dir / f".{name}.tmp"
            tmp.write_text(raw)
            tmp.replace(self.spill_dir / name)  # atomic: a reader never sees half a file
            raw = json.dumps({"__spill__": name})
        now = datetime.now(UTC)
        with self._conn() as c:
            c.execute(
                "INSERT INTO http_cache(key, source, body_json, status, fetched_at, ttl_s, expires_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET body_json=excluded.body_json, "
                "status=excluded.status, fetched_at=excluded.fetched_at, ttl_s=excluded.ttl_s, "
                "expires_at=excluded.expires_at",
                (
                    key,
                    source,
                    raw,
                    status,
                    now.isoformat(timespec="seconds"),
                    ttl_s,
                    (now + timedelta(seconds=ttl_s)).isoformat(timespec="seconds"),
                ),
            )


def cache_key(method: str, url: str, params: dict[str, Any] | None, body: Any) -> str:
    """Credentials are headers/params we add later, so they never enter the key."""
    payload = json.dumps(
        [method.upper(), url, sorted((params or {}).items()), body], sort_keys=True, default=str
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class ScholarlyHttp:
    def __init__(
        self,
        credentials: Callable[[], Credentials] = Credentials,
        cache: CacheStore | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 5,
        max_rate_limit_retries: int = 9,
        sleep: Callable[[float], Any] = asyncio.sleep,
        on_retry: Callable[[str], None] | None = None,
    ) -> None:
        self._credentials = credentials
        self.cache = cache
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(30, connect=10),
            headers={"User-Agent": USER_AGENT},
            transport=transport,
            follow_redirects=True,
        )
        self._buckets: dict[str, TokenBucket] = {}
        self.max_retries = max_retries
        # 429s are expected on the shared keyless S2 pool: wait them out (~5 min worst case) rather than fail.
        self.max_rate_limit_retries = max_rate_limit_retries
        self._sleep = sleep
        self.on_retry = on_retry
        self.stats = {"requests": 0, "cache_hits": 0, "retries": 0}

    def credentials(self) -> Credentials:
        return self._credentials()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _bucket(self, host: str, creds: Credentials) -> TokenBucket:
        rate = host_rate(host, creds)
        b = self._buckets.get(host)
        if b is None:
            b = self._buckets[host] = TokenBucket(rate)
        elif b.rate != rate:
            b.set_rate(rate)
        return b

    async def get_json(
        self, url: str, params: dict[str, Any] | None = None, *, ttl_s: int = 7 * 86400
    ) -> Any:
        return await self.request_json("GET", url, params=params, ttl_s=ttl_s)

    async def get_text(
        self, url: str, params: dict[str, Any] | None = None, *, ttl_s: int = 7 * 86400
    ) -> str:
        out = await self.request_json("GET", url, params=params, ttl_s=ttl_s, text=True)
        assert isinstance(out, str)
        return out

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        ttl_s: int = 7 * 86400,
        text: bool = False,
    ) -> Any:
        key = cache_key(method, url, params, json_body)
        if self.cache is not None and ttl_s > 0 and (hit := self.cache.get(key)) is not None:
            self.stats["cache_hits"] += 1
            return hit
        host = urlsplit(url).hostname or ""
        creds = self._credentials()
        headers: dict[str, str] = {}
        q = dict(params or {})
        if host == S2_HOST and creds.s2_api_key:
            headers["x-api-key"] = creds.s2_api_key
        if host == OPENALEX_HOST and creds.openalex_email:
            q["mailto"] = creds.openalex_email
        if host == OPENALEX_HOST and creds.openalex_api_key:
            q["api_key"] = creds.openalex_api_key
        attempt = 0
        while True:
            await self._bucket(host, creds).acquire()
            self.stats["requests"] += 1
            try:
                r = await self._client.request(method, url, params=q, json=json_body, headers=headers)
            except httpx.TransportError as e:
                if attempt >= self.max_retries:
                    raise
                status, retry_after = None, None
                log.info("transport error on %s (%s); retrying", host, type(e).__name__)
            else:
                if r.status_code < 400:
                    data: Any = r.text if text else r.json()
                    if self.cache is not None and ttl_s > 0:
                        self.cache.put(key, host, r.status_code, data, ttl_s)
                    return data
                status = r.status_code
                budget = self.max_rate_limit_retries if status == 429 else self.max_retries
                if status not in (429, 500, 502, 503, 504) or attempt >= budget:
                    raise HttpError(status, url, r.text)
                retry_after = r.headers.get("retry-after")
                if retry_after and retry_after.isdigit() and float(retry_after) > MAX_RETRY_AFTER_S:
                    # e.g. OpenAlex's keyless daily budget: "come back in 19 hours". Waiting would hold the
                    # job worker for that long, so give up now; the caller reports it in a sentence.
                    raise HttpError(status, url, f"retry-after {retry_after}s: {r.text}", float(retry_after))
            attempt += 1
            self.stats["retries"] += 1
            delay = float(retry_after) if retry_after and retry_after.isdigit() else min(60.0, 2.0**attempt)
            delay *= 1 + random.random() * 0.25
            log.info("%s %s → %s; backing off %.1fs (attempt %d)", method, host, status, delay, attempt)
            if self.on_retry and attempt >= 2:
                what = "rate-limited" if status == 429 else f"returned {status}" if status else "unreachable"
                self.on_retry(
                    f"{_HOST_NAMES.get(host, host)} {what}; retrying in {delay:.0f} s (attempt {attempt})"
                )
            await self._sleep(delay)


class NotAPdf(RuntimeError):
    pass


async def download_pdf(
    http: ScholarlyHttp, url: str, dest: Path, *, max_bytes: int = 200 * 1024 * 1024
) -> int:
    """Stream a PDF to `dest` (via `<dest>.part`, then an atomic rename). Same politeness as the API calls:
    the host's token bucket and the retry/backoff policy. Returns the size. Never cached in http_cache."""
    host = urlsplit(url).hostname or ""
    creds = http.credentials()
    tmp = dest.with_name(dest.name + ".part")
    attempt = 0
    while True:
        await http._bucket(host, creds).acquire()
        http.stats["requests"] += 1
        status: int | None = None
        try:
            async with http._client.stream("GET", url) as r:
                status = r.status_code
                if status < 400:
                    size = 0
                    with tmp.open("wb") as f:
                        async for block in r.aiter_bytes(1 << 16):
                            if size == 0 and not block.lstrip()[:5].startswith(b"%PDF"):
                                raise NotAPdf(f"{url} did not return a PDF")
                            size += len(block)
                            if size > max_bytes:
                                raise NotAPdf(f"{url} is larger than {max_bytes // (1024 * 1024)} MB")
                            f.write(block)
                    tmp.replace(dest)
                    return size
                body = (await r.aread()).decode("utf-8", "ignore")
                budget = http.max_rate_limit_retries if status == 429 else http.max_retries
                if status not in (429, 500, 502, 503, 504) or attempt >= budget:
                    raise HttpError(status, url, body)
        except NotAPdf:
            tmp.unlink(missing_ok=True)
            raise
        except httpx.TransportError:
            if attempt >= http.max_retries:
                tmp.unlink(missing_ok=True)
                raise
        attempt += 1
        http.stats["retries"] += 1
        delay = min(60.0, 2.0**attempt) * (1 + random.random() * 0.25)
        if http.on_retry and attempt >= 2:
            what = "rate-limited" if status == 429 else f"returned {status}" if status else "unreachable"
            http.on_retry(
                f"{_HOST_NAMES.get(host, host)} {what}; retrying in {delay:.0f} s (attempt {attempt})"
            )
        await http._sleep(delay)


def credentials_from_prefs(db: Any) -> Callable[[], Credentials]:
    """Read the S2 and OpenAlex keys (keyring) and OpenAlex email (settings table) on every call."""
    from paperpath.services import prefs, secrets

    def read() -> Credentials:
        with db.read() as c:
            email = prefs.get_pref(c, "openalex_email")
        return Credentials(
            s2_api_key=secrets.get_secret(secrets.S2_API_KEY),
            openalex_email=email or None,
            openalex_api_key=secrets.get_secret(secrets.OPENALEX_API_KEY),
        )

    return read
