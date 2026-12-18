"""Secrets and contact details never reach the log, however a library formats its message."""

from __future__ import annotations

import logging

from paperpath.logging_setup import RedactingFilter, redact


def test_query_parameter_secrets_in_logged_urls_are_redacted():
    """Seen live: httpx logs every request URL at INFO, and the OpenAlex api_key and mailto email went into
    the log in full."""
    url = (
        "https://api.openalex.org/works?filter=openalex_id%3AW1%7CW2&per-page=50"
        "&mailto=someone%40example.org&api_key=OAKEYabc123SECRET"
    )
    out = redact(f'HTTP Request: GET {url} "HTTP/1.1 200 OK"')
    assert "OAKEYabc123SECRET" not in out and "someone%40example.org" not in out
    assert "filter=openalex_id%3AW1%7CW2" in out and "per-page=50" in out  # the rest stays readable
    assert "HTTP/1.1 200 OK" in out
    assert "sort_key=year" in redact("GET /x?sort_key=year")  # only whole parameter names


def test_httpx_style_records_with_args_are_redacted_by_the_handler_filter():
    seen: list[str] = []

    class Keep(logging.Handler):
        def emit(self, record):
            seen.append(self.format(record))

    h = Keep()
    h.addFilter(RedactingFilter())
    log = logging.getLogger("httpx-test")
    log.addHandler(h)
    log.setLevel(logging.INFO)
    try:  # httpx passes the URL as an argument, not inside the message string
        log.info(
            'HTTP Request: %s %s "%s %d %s"',
            "GET",
            "https://api.openalex.org/works?api_key=SECRET42",
            "HTTP/1.1",
            200,
            "OK",
        )
    finally:
        log.removeHandler(h)
    assert seen and "SECRET42" not in seen[0] and "api_key=…[redacted]" in seen[0]


def test_modal_tokens_are_redacted():
    """M9a-3 (Fable 38): a Modal token ID and secret never reach the log, whatever logs them."""
    out = redact("modal client ak-4Fq9ZtA1bC2dE3fG secret as-Zx81LmNo27PqRs45")
    assert "4Fq9ZtA1bC2dE3fG" not in out and "Zx81LmNo27PqRs45" not in out
    assert "task-queue" in redact("task-queue as-is mask-it")  # ordinary words with a/k/s stay readable
