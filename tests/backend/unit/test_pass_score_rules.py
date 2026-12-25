"""M14 §14.1 rules, without a model: the pass out of 10, which answers count, what evidence survives, and
what a wrong or missing point may say. The grader's output is built by hand (the PassScore model)."""

from __future__ import annotations

import pytest

from paperpath.agents.outputs import PassScore
from paperpath.services import pass_scores as ps

PASSAGES = [
    {"n": 1, "page0": 2, "section": "Method",
     "text": "GridPool divides every region of interest into a 7 by 7 grid and max-pools the features inside "
             "each cell, so every region gives the same output size."},
    {"n": 2, "page0": 4, "section": "Results",
     "text": "Training is nine times faster than the per-region baseline, and testing is two hundred times "
             "faster on the same hardware."},
]  # fmt: skip


def items(*answers: str, kinds: tuple[str, ...] | None = None) -> list[dict]:
    kinds = kinds or tuple("paper" for _ in answers)
    return [
        {"key": f"p1.q{i}", "kind": k, "question": f"Question {i}?", "answer": a}
        for i, (a, k) in enumerate(zip(answers, kinds, strict=True), 1)
    ]


def out(**kw) -> PassScore:
    return PassScore.model_validate(kw)


@pytest.mark.parametrize(
    ("scores", "want"), [([1, 1, 1, 2], 3.1), ([3, 3, 3, 3], 7.5), ([4, 3], 8.8), ([1], 2.5), ([], None)]
)
def test_the_pass_is_out_of_ten_rounded_half_up(scores, want):
    assert ps.overall(scores) == want


def test_half_up_not_bankers_rounding():
    assert ps.overall([1, 0]) == 1.3  # 10 × 1/8 = 1.25
    assert ps.overall([1, 2]) == 3.8  # 10 × 3/8 = 3.75
    assert ps.overall([0, 1, 0, 0, 0]) == 0.5


def test_own_answers_are_not_scored_and_empty_scored_answers_count_zero():
    its = items("Fixed grids pool regions.", "", "I learned a lot.", kinds=("paper", "judgement", "own"))
    res = ps.apply(
        out(
            questions=[
                {"n": 1, "score": 4},
                {"n": 2, "score": 3},
                {"n": 3, "score": 2, "missing": [{"text": "a"}, {"text": "b"}]},
            ]
        ),
        its,
        PASSAGES,
    )
    by = {q["n"]: q for q in res["questions"]}
    assert by[1]["score"] == 4
    assert by[2]["score"] == 0, "an empty scored answer counts 0, whatever the grader said"
    assert by[3]["score"] is None and len(by[3]["missing"]) <= 1, "own: no score, at most one missing point"
    assert res["scored"] == 2 and res["overall"] == ps.overall([4, 0])
    assert res["answered"] == 2 and res["total"] == 3


def test_an_all_own_pass_has_no_number():
    res = ps.apply(out(questions=[{"n": 1}]), items("Done.", kinds=("own",)), PASSAGES)
    assert res["overall"] is None and res["scored"] == 0


def test_unknown_and_repeated_numbers_are_ignored_and_points_are_cut_to_three():
    res = ps.apply(
        out(
            questions=[
                {"n": 1, "score": 2, "wrong": [{"text": f"w{i}"} for i in range(6)]},
                {"n": 1, "score": 4},
                {"n": 9, "score": 4},
            ]
        ),
        items("An answer."),
        PASSAGES,
    )
    (q,) = res["questions"]
    assert q["score"] == 2, "the first entry for a number wins"
    assert len(q["wrong"]) == 3


def test_a_scored_answer_the_grader_skipped_fails_the_score():
    with pytest.raises(ps.ScoreError):
        ps.apply(out(questions=[]), items("An answer."), PASSAGES)


def test_a_found_quote_keeps_the_passage_page_and_shows_the_papers_own_words():
    res = ps.apply(
        out(
            questions=[
                {
                    "n": 1,
                    "score": 3,
                    "right": [
                        {
                            "text": "You have the grid right.",
                            "passage": 1,
                            "quote": "divides every region of interest into a 7 by 7 grid",
                        },
                        {
                            "text": "Made up.",
                            "passage": 1,
                            "quote": "a sentence this paper never wrote at all",
                        },
                        {
                            "text": "Tagged.",
                            "passage": 1,
                            "quote": "divides every <b>region</b> of interest into a 7",
                        },
                    ],
                }
            ]
        ),
        items("The grid."),
        PASSAGES,
    )
    found, made_up, tagged = res["questions"][0]["right"]
    assert found["page"] == 2 and found["span"] in PASSAGES[0]["text"]
    assert "page" not in made_up and "span" not in made_up and made_up["text"], (
        "the point stays, without a page"
    )
    assert "span" not in tagged and "page" not in tagged


def test_wrong_and_missing_points_carry_a_page_never_the_papers_words():
    res = ps.apply(
        out(
            questions=[
                {
                    "n": 1,
                    "score": 1,
                    "wrong": [
                        {
                            "text": "The speed-up you give is wrong.",
                            "passage": 2,
                            "quote": "Training is nine times faster than the per-region baseline",
                        }
                    ],
                    "missing": [
                        {
                            "text": "Training is nine times faster than the per-region baseline, says the paper.",
                            "passage": 2,
                        }
                    ],
                }
            ]
        ),
        items("It is faster."),
        PASSAGES,
    )
    q = res["questions"][0]
    assert q["wrong"][0]["page"] == 4 and "span" not in q["wrong"][0]
    pasted = q["missing"][0]
    assert pasted.get("trimmed") and "nine times" not in pasted["text"], (
        "a point that pastes the paper is cut"
    )
    assert pasted["page"] == 4


def test_the_hash_moves_with_any_answer_question_or_path_change():
    base = items("a", "b")
    h = ps.answers_hash(1, None, base)
    assert ps.answers_hash(1, None, items("a", "b")) == h
    assert ps.answers_hash(1, None, items("a ", "b")) == h, "surrounding space isn't a change"
    assert ps.answers_hash(1, None, items("a", "c")) != h
    renamed = [dict(x) for x in base]
    renamed[1]["question"] = "Another question?"
    assert ps.answers_hash(1, None, renamed) != h
    assert ps.answers_hash(1, None, base[::-1]) != h
    assert ps.answers_hash(2, "path-1", base) != ps.answers_hash(2, "path-2", base)
