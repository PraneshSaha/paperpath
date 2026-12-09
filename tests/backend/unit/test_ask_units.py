"""Small pieces of M2 Ask: rank fusion, FTS sanitising, section matching, anchor context, turns."""

from __future__ import annotations

from paperpath.agents.capabilities.reader import fts_query, rrf
from paperpath.services import paper_text


def test_rrf_rewards_agreement():
    assert rrf([1, 2, 3], [3, 1, 4])[:2] == [1, 3]
    assert rrf([], [5, 6]) == [5, 6]
    assert rrf([], []) == []


def test_fts_query_quotes_words_and_drops_operators():
    q = fts_query('pooling NEAR(grid) OR "x" -drop * ^col:')
    assert q == '"pooling" OR "NEAR" OR "grid" OR "OR" OR "drop" OR "col"'
    assert fts_query("?? !") == ""


SECS = [
    {
        "id": "a",
        "idx": 0,
        "title": "Abstract",
        "level": 1,
        "page_start": 0,
        "page_end": 0,
        "char_start": 0,
        "char_end": 100,
    },
    {
        "id": "b",
        "idx": 1,
        "title": "3 Method",
        "level": 1,
        "page_start": 1,
        "page_end": 1,
        "char_start": 100,
        "char_end": 400,
    },
    {
        "id": "c",
        "idx": 2,
        "title": "3.2 Grid pooling",
        "level": 2,
        "page_start": 1,
        "page_end": 1,
        "char_start": 250,
        "char_end": 400,
    },
]


def test_find_section_by_number_title_or_words():
    assert paper_text.find_section(SECS, "3")["id"] == "b"
    assert paper_text.find_section(SECS, "§3.2")["id"] == "c"
    assert paper_text.find_section(SECS, "method")["id"] == "b"
    assert paper_text.find_section(SECS, "grid")["id"] == "c"
    assert paper_text.find_section(SECS, "nothing like it") is None


def test_section_for_offset_picks_innermost():
    assert paper_text.section_for_offset(SECS, 300, None)["id"] == "c"
    assert paper_text.section_for_offset(SECS, 120, None)["id"] == "b"
    assert paper_text.section_for_offset(SECS, None, 1)["id"] == "c"


def test_anchor_context_is_the_surrounding_paragraph(monkeypatch):
    pages = ["Intro text.\n\nFirst para about boxes. Region proposals are slow.\n\nSecond para.", "Page two."]
    monkeypatch.setattr(paper_text, "page_text", lambda f, i: pages[i])
    f = {"page_offsets_json": f"[0, {len(pages[0]) + 1}]", "path": "x"}
    off = pages[0].index("Region proposals")
    ctx = paper_text.anchor_context(f, off, "Region proposals", 0)
    assert ctx == "First para about boxes. Region proposals are slow."
    assert paper_text.span(f, len(pages[0]) - 4, len(pages[0]) + 5) == "ara.\nPage"


def test_turns_hide_the_prompt_template_and_tool_steps():
    from pydantic_ai.conversation_store import ConversationEntry
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, UserPromptPart

    from paperpath.services.qa import turns_from_entries

    user = '<passage page="2" section="3">A &amp; B</passage>\n<question>Why &lt;this&gt;?</question>'
    entries = [
        ConversationEntry(id="e1", parent_id=None, message=ModelRequest(parts=[UserPromptPart(user)])),
        ConversationEntry(
            id="e2", parent_id="e1", message=ModelResponse(parts=[ToolCallPart("get_outline", {})])
        ),
        ConversationEntry(
            id="e3", parent_id="e2", message=ModelResponse(parts=[TextPart("Because.")], model_name="m")
        ),
    ]
    turns = turns_from_entries(entries, {"e3": [{"kind": "section", "label": "3"}]})
    assert turns[0] == {"role": "user", "text": "Why <this>?", "quote": "A & B", "image": False}
    assert turns[1]["text"] == "Because." and turns[1]["refs"][0]["label"] == "3" and turns[1]["model"] == "m"
    assert len(turns) == 2
