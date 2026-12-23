"""M13 §13.1 12: placing an old reader question needs its quote found once (a wrong mark is worse than none)."""

from __future__ import annotations

from types import SimpleNamespace

from paperpath.services.question_pins import _group, find_span


def _pages(*texts: str) -> dict:
    return {i: SimpleNamespace(text=t) for i, t in enumerate(texts)}


Q = "GridPool divides every region into a grid"


def test_a_unique_exact_match_on_its_page_is_found_with_raw_spacing():
    pages = _pages("intro", f"Method. {Q}, then pools.", "end")
    hit = find_span(pages, 1, "GridPool divides every  region\ninto a grid")
    assert hit is not None and hit[0] == 1
    assert pages[1].text[hit[1] : hit[2]] == Q


def test_a_quote_twice_on_its_page_is_not_placed():
    assert find_span(_pages(f"{Q}. Again: {Q}."), 0, Q) is None


def test_a_neighbour_page_is_tried_only_when_its_page_has_none_and_must_be_unique():
    assert find_span(_pages("x", "nothing here", f"{Q}."), 1, Q) == (2, 0, len(Q))
    assert find_span(_pages(f"{Q}.", "nothing here", f"{Q}."), 1, Q) is None


def test_fuzzy_only_for_long_quotes_and_a_close_match():
    long_q = "Sharing features across all regions is the key to fast detection"
    text = "We find that sharing features across all regions is the key to fast detection overall."
    assert find_span(_pages(text), 0, long_q.replace("all ", "the ")) is not None  # one word off: ≥ 92
    assert find_span(_pages("a totally different sentence about pooling"), 0, long_q) is None
    assert find_span(_pages("short quote here"), 0, "short quota") is None  # under 24 chars: exact only


def test_chains_merge_but_stop_at_twelve_lines():
    def pin(i: int, y: float, created: str) -> dict:
        return {
            "id": f"an-{i}",
            "rects": [[72, y, 300, y + 10], [72, y - 13, 300, y - 3]],
            "created_at": created,
        }

    # 14 two-line selections, each one line below the last: one chain of 15 lines
    pins = [pin(i, 700 - 13 * i, f"2026-01-01T00:00:{i:02d}") for i in range(14)]
    groups = _group(pins)
    assert len(groups) == 2 and len(groups[0]) == 11 and sum(len(g) for g in groups) == 14
    assert groups[0][0]["id"] == "an-0"  # keyed by the oldest
