"""A reader answer shows once: a model that writes the answer, calls a tool, then writes it again
(seen live with deepseek-flash) gets one copy; distinct text across responses is all kept."""

from __future__ import annotations

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

from paperpath.services.qa import answer_text

ANSWER = (
    '"NCE" stands for **noise-contrastive estimation**, an estimation principle that fits a model by '
    "teaching it to tell data from noise samples (Gutmann and Hyvärinen, p. 2)."
)


def r(*parts):
    return ModelResponse(parts=list(parts))


def test_an_answer_rewritten_after_a_tool_call_shows_once():
    redraft = ANSWER.replace("fits a model", "fits the model")
    out = answer_text([r(TextPart(ANSWER), ToolCallPart("cite_reading", {})), r(TextPart(redraft))])
    assert out.count("noise-contrastive estimation") == 1 and "fits the model" in out  # the last draft


def test_distinct_text_across_responses_is_all_kept():
    intro = "Section 2.3 defines the loss; here is what it means for the encoder and why it works."
    out = answer_text([r(TextPart(intro), ToolCallPart("get_section", {})), r(TextPart(ANSWER))])
    assert intro in out and ANSWER in out
    short = answer_text([r(TextPart(ANSWER)), r(TextPart("See also §4."))])
    assert "See also" in short and ANSWER in short
