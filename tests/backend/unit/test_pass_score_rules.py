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


def _missing(text: str, answer: str = "It is faster.", **kw) -> dict:
    res = ps.apply(
        out(questions=[{"n": 1, "score": 1, "missing": [{"text": text, **kw}]}]), items(answer), PASSAGES
    )
    return res["questions"][0]["missing"][0]


def test_a_cut_point_keeps_its_own_reasoning_and_loses_only_the_copied_words():
    p = _missing(
        "You never say how big the gain is; the paper claims training is nine times faster than the "
        "per-region baseline, so put a number on the speed-up you describe.",
        passage=2,
    )
    assert p.get("trimmed") and "nine times faster than the per-region" not in p["text"]
    assert "put a number on the speed-up" in p["text"] and "how big the gain is" in p["text"], p["text"]
    assert "…" in p["text"] and p["page"] == 4


def test_a_paraphrase_is_not_a_copy():
    p = _missing(
        "You leave out how much quicker training gets compared with running a network per region.", passage=2
    )
    assert not p.get("trimmed") and p["text"].startswith("You leave out"), p


def test_quoting_the_learners_own_words_back_is_not_a_copy():
    answer = "Training is nine times faster than the per-region baseline, which is the whole point."
    p = _missing(
        "You wrote that training is nine times faster than the per-region baseline but not why the grid makes "
        "that possible.",
        answer=answer,
        passage=2,
    )
    assert not p.get("trimmed") and "nine times faster" in p["text"], p


def test_a_point_that_is_only_the_papers_words_falls_back_to_where_to_look_with_a_page():
    p = _missing("Training is nine times faster than the per-region baseline.")
    assert p.get("trimmed") and p["text"].startswith("Look at p. 5"), p
    assert p["page"] == 4, "no passage named: the page comes from where the copied words are"


@pytest.mark.parametrize(
    ("text", "want", "page"),
    [
        ("You miss the cost of the grid; see passage 2.", "see p. 5", 4),
        ("Check passages 1 and 2 for the claim.", "pp. 3, 5", 2),
        ("Look at passage 9 again.", "the paper", None),
    ],
)
def test_passage_numbers_become_pages(text, want, page):
    p = _missing(text)
    assert want in p["text"] and "passage" not in p["text"].lower(), p
    assert p.get("page") == page


def test_passage_numbers_become_pages_on_right_points_too():
    res = ps.apply(
        out(questions=[{"n": 1, "score": 3, "right": [{"text": "Good, as passage 1 says.", "passage": 1}]}]),
        items("Grids."),
        PASSAGES,
    )
    assert res["questions"][0]["right"][0]["text"] == "Good, as p. 3 says."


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


# ---- M14b §14.6: the trend -----------------------------------------------------------------------------
def _trend_db():
    import sqlite3

    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute(
        "CREATE TABLE pass_scores (id TEXT PRIMARY KEY, paper_id INTEGER, pass_no INTEGER, path_id TEXT, "
        "status TEXT, answers_hash TEXT, overall REAL, result_json TEXT, created_at TEXT)"
    )
    return c


def _score(c, i: int, status: str, h: str, overall, keys, *, pass_no: int = 1, path_id=None, questions=None):
    import json

    qs = [{"key": k, "question": (questions or {}).get(k, k.upper() + "?")} for k in keys]
    c.execute(
        "INSERT INTO pass_scores VALUES (?,?,?,?,?,?,?,?,?)",
        (
            f"s{i}",
            1,
            pass_no,
            path_id,
            status,
            h,
            overall,
            json.dumps({"questions": qs}),
            f"2026-12-26T10:00:{i:02d}",
        ),
    )


def test_the_trend_is_the_last_five_done_scores_of_different_answers():
    from paperpath.services.pass_scores import trend

    c = _trend_db()
    k = ["p1.a", "p1.b"]
    _score(c, 1, "done", "A", 4.0, k)
    _score(c, 2, "failed", "B", None, k)  # failed and running rows never count
    _score(c, 3, "done", "B", 5.0, k)
    _score(c, 4, "running", "C", None, k)
    t = trend(c, 1, 1, None)
    assert [p["overall"] for p in t] == [4.0, 5.0] and not any(p["break"] for p in t)
    # A → B → A: the answers scored twice appear once, as their newest score, and the line ends at the latest
    _score(c, 5, "done", "A", 4.5, k)
    t = trend(c, 1, 1, None)
    assert [p["score_id"] for p in t] == ["s3", "s5"]
    # at most five, oldest first
    for i, h in enumerate("DEFGH", start=6):
        _score(c, i, "done", h, float(i), k)
    t = trend(c, 1, 1, None)
    assert (
        len(t) == 5
        and t[-1]["score_id"] == "s10"
        and [p["overall"] for p in t] == sorted(p["overall"] for p in t)
    )


def test_the_trend_breaks_on_a_changed_set_of_questions_not_on_a_rename():
    from paperpath.services.pass_scores import trend

    c = _trend_db()
    _score(c, 1, "done", "A", 3.0, ["p2.x", "p2.y"], pass_no=2, path_id="P")
    _score(c, 2, "done", "B", 4.0, ["p2.y", "p2.x"], pass_no=2, path_id="P", questions={"p2.x": "Renamed?"})
    _score(c, 3, "done", "C", 5.0, ["p2.x", "p2.y", "p2.z"], pass_no=2, path_id="P")
    _score(c, 4, "done", "D", 6.0, ["p2.x", "p2.y", "p2.z"], pass_no=2, path_id="P")
    # another path's pass 2 is its own line
    _score(c, 5, "done", "E", 9.0, ["p2.q"], pass_no=2, path_id="Q")
    t = trend(c, 1, 2, "P")
    assert [p["break"] for p in t] == [False, False, True, False]
    assert [p["overall"] for p in trend(c, 1, 2, "Q")] == [9.0]
