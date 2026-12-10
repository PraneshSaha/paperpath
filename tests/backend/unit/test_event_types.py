"""Every event the backend publishes is listened for by the frontend's EventSource.

Named SSE events only reach listeners registered for that name (frontend/src/lib/sse.ts EVENT_TYPES), so an
event missing there is silently dropped in the browser. M4's quiz/review/habit events were, until this test.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_published_events_are_subscribed_in_the_frontend() -> None:
    sse = (ROOT / "frontend/src/lib/sse.ts").read_text()
    listened = set(
        re.findall(r'"([a-z_]+\.[a-z_]+)"', sse.split("EVENT_TYPES", 1)[1].split("as const", 1)[0])
    )
    published: set[str] = set()
    for f in (ROOT / "backend/paperpath").rglob("*.py"):
        published |= set(re.findall(r'publish\(\s*"([a-z_]+\.[a-z_]+)"', f.read_text()))
    assert published, "found no publish() calls: the pattern is stale"
    assert published <= listened, f"not in EVENT_TYPES: {sorted(published - listened)}"
