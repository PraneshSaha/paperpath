"""Golden-path eval (M3 W7): replay each recorded topic offline and check the invariants.

Fixtures come from `paperpath dev record-golden <topic>` (OpenAlex route, steps 2–5 and 7). Every
request is served from the fixture; anything else raises NetworkRefused, so the test never touches the
network and fails if the builder starts asking for something new.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from paperpath.pathbuilder.golden import TOPICS, load, replay, spine_titles

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "golden_paths"

# Checks that fail for a reason outside the builder, each with why. Anything else failing fails the test.
KNOWN_GAPS = {
    ("gnn", "must-include papers on the spine"): (
        "OpenAlex stores GIN (arXiv 1810.00826, W2894175828) under a wrong title, so no title search finds "
        "“How Powerful are Graph Neural Networks?”; the S2 route finds it"
    ),
}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def refuse(*a: object, **k: object) -> None:
        raise AssertionError("golden replay tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_every_golden_topic_is_recorded() -> None:
    assert sorted(p.name.removesuffix(".json.gz") for p in FIXTURES.glob("*.json.gz")) == sorted(TOPICS)


@pytest.mark.parametrize("topic", TOPICS)
async def test_golden_topic_replays_offline_with_its_invariants(topic: str) -> None:
    fx = load(FIXTURES / f"{topic}.json.gz")
    res, checks = await replay(fx)
    failed = {name: detail for name, ok, detail in checks if not ok}
    known = {name for (t, name) in KNOWN_GAPS if t == topic}
    assert set(failed) == known, failed  # a known gap that starts passing should be removed from the list
    got = res.summary()
    # a stable summary: same spine in the same order, same stage split, same pool
    assert spine_titles(got) == spine_titles(fx["summary"])
    assert got["stages"] == fx["summary"]["stages"]
    assert got["pool_size"] == fx["summary"]["pool_size"]
