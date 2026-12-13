"""Errors from outside services read as plain sentences: one per kind of failure, never exception names or
raw error text (which can carry URLs, keys or stack details)."""

import httpx
import pytest

from paperpath.ingest.http import HttpError, unreachable_message

URL = "https://export.arxiv.org/api/query?search_query=secret-term"
FAILURES = {
    "denied": [HttpError(401, URL), HttpError(403, URL)],
    "rate_limited": [HttpError(429, URL)],
    "server": [HttpError(500, URL), HttpError(503, URL)],
    "bad_request": [HttpError(404, URL), HttpError(400, URL)],
    "offline": [
        httpx.ConnectError("boom secret-term"),
        OSError("boom secret-term"),
        httpx.ReadTimeout("boom"),
    ],
}


def test_each_kind_of_failure_gets_its_own_message():
    by_kind = {k: {unreachable_message("arXiv", e) for e in errs} for k, errs in FAILURES.items()}
    assert all(len(msgs) == 1 for msgs in by_kind.values()), by_kind  # same cause → same sentence
    assert len({next(iter(m)) for m in by_kind.values()}) == len(FAILURES)  # different causes → different
    # the service is named, so you know which one failed
    assert all("arXiv" in m for msgs in by_kind.values() for m in msgs)


@pytest.mark.parametrize("err", [e for errs in FAILURES.values() for e in errs], ids=repr)
def test_no_exception_name_or_raw_text_leaks(err: BaseException) -> None:
    msg = unreachable_message("arXiv", err)
    assert type(err).__name__ not in msg and "Error" not in msg and "Exception" not in msg
    assert "boom" not in msg and "secret-term" not in msg and "export.arxiv.org" not in msg
    assert str(getattr(err, "status", "-")) not in msg  # no bare status codes either
