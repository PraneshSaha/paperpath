"""Rotating file + console logging with secret redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from paperpath.config import Settings

_SECRET_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9_\-]{8})[A-Za-z0-9_\-]+"),  # openai / anthropic style
    re.compile(r"(xai-[A-Za-z0-9]{4})[A-Za-z0-9]+"),
    re.compile(
        r"(?<![A-Za-z0-9])(a[ks]-[A-Za-z0-9]{2})[A-Za-z0-9]{6,}"
    ),  # Modal token id (ak-) and secret (as-)
    re.compile(r"((?:x-api-key|authorization|x-paperpath-token)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+", re.I),
    # query parameters in logged URLs (httpx logs every request URL at INFO): OpenAlex's api_key, and the
    # contact email sent as mailto (seen live: both in the log in full)
    re.compile(r"((?<![A-Za-z0-9_])(?:api_key|apikey|key|mailto|token)=)[^&\s\"']+", re.I),
]


def redact(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub(lambda m: m.group(1) + "…[redacted]", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def setup_logging(settings: Settings) -> None:
    settings.ensure_dirs()
    root = logging.getLogger()
    root.setLevel(settings.log_level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(settings.log_path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    sh = logging.StreamHandler()
    for h in (fh, sh):
        h.setFormatter(fmt)
        h.addFilter(RedactingFilter())
        root.addHandler(h)
