"""Errors from outside services read as plain sentences, never exception names."""

import httpx
import pytest

from paperpath.ingest.http import HttpError, unreachable_message


@pytest.mark.parametrize(
    ("err", "words"),
    [
        (HttpError(403, "https://export.arxiv.org/api/query"), "refused"),
        (HttpError(429, "https://export.arxiv.org/api/query"), "limiting"),
        (HttpError(503, "https://export.arxiv.org/api/query"), "having trouble"),
        (HttpError(404, "https://export.arxiv.org/api/query"), "couldn't handle"),
        (httpx.ConnectError("boom"), "internet connection"),
        (OSError("boom"), "internet connection"),
    ],
)
def test_plain_sentence(err: BaseException, words: str) -> None:
    msg = unreachable_message("arXiv", err)
    assert words in msg
    assert type(err).__name__ not in msg
    assert "Error" not in msg and "boom" not in msg
