"""Spaced review (docs/phases/M4.md W4): due cards, grading an answer, rating, adding cards."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.agents.deps import Input, QuizDeps
from paperpath.api.deps import DB, RT
from paperpath.review import fsrs
from paperpath.services import quiz as qsvc

router = APIRouter(tags=["review"])

NO_ANSWER_YET = (
    "No answer yet. Ask about this highlight in the reader (Explain or a thread) and the answer appears here."
)


def _source(c: Any, card: dict[str, Any]) -> dict[str, Any]:
    title = None
    if card["paper_id"]:
        r = c.execute("SELECT title FROM papers WHERE id = ?", (card["paper_id"],)).fetchone()
        title = r[0] if r else None
    concept = None
    if card["concept_id"]:
        r = c.execute("SELECT name FROM concepts WHERE id = ?", (card["concept_id"],)).fetchone()
        concept = {"id": card["concept_id"], "name": r[0]} if r else None
    st = qsvc.short_title(title) if title else "a paper"
    label = {
        "quiz": f"from: {st} quiz miss",
        "highlight": f"from: confusing highlight · {st}" + (f" p.{card['page']}" if card["page"] else ""),
        "manual": f"added from {st}" + (f" p.{card['page']}" if card["page"] else ""),
    }.get(card["source_kind"], "")
    if concept:
        label += f" · concept {concept['name']}"
    return {
        "label": label,
        "paper_id": card["paper_id"],
        "paper_title": title,
        "page": card["page"],
        "concept": concept,
    }


@router.get("/review/due")
async def due(db: DB) -> dict[str, Any]:
    with db.read() as c:
        cards = fsrs.due(c)
        out = [
            {"id": x["id"], "front": x["front"], "source": _source(c, x), "kind": x["source_kind"]}
            for x in cards
        ]
        total = c.execute("SELECT COUNT(*) FROM review_cards WHERE is_suspended = 0").fetchone()[0]
        return {"count": fsrs.count_due(c), "cards": out, "next_due": fsrs.next_due(c), "total": total}


@router.get("/review/count")
async def count(db: DB) -> dict[str, int]:
    with db.read() as c:
        return {"due": fsrs.count_due(c)}


async def _back(rt: Any, card: dict[str, Any]) -> str:
    """A highlight card's back is the latest answer in a thread on that highlight, once there is one."""
    if card["back"] or not card["annotation_id"]:
        return str(card["back"] or "")
    from paperpath.services.qa import service

    with rt.db.read() as c:
        tids = [
            r[0]
            for r in c.execute(
                "SELECT id FROM threads WHERE annotation_id = ? ORDER BY updated_at DESC",
                (card["annotation_id"],),
            )
        ]
    for tid in tids:
        t = await service(rt).get_thread(tid)
        answers = [x["text"] for x in t["turns"] if x["role"] == "assistant"]
        if answers:
            async with rt.db.write() as c:
                c.execute("UPDATE review_cards SET back = ? WHERE id = ?", (answers[-1], card["id"]))
            return str(answers[-1])
    return ""


class CheckIn(BaseModel):
    answer: str = Field(default="", max_length=4000)


@router.post("/review/{card_id}/check")
async def check(card_id: str, body: CheckIn, db: DB, rt: RT) -> dict[str, Any]:
    """Reveal the back, grade the answer (agent for free text) and suggest a rating."""
    from paperpath.services.agent_runs import error_message

    with db.read() as c:
        card = fsrs.get(c, card_id)
        if card is None:
            raise HTTPException(404, "no such card")
    back = await _back(rt, card)
    score, feedback, graded = 0.0, "No answer given, so this counts as not remembered.", False
    if body.answer.strip() and back:
        try:
            g = (
                await rt.factory.run(
                    "review_grade",
                    QuizDeps(
                        input=Input.model_validate(
                            {"front": card["front"], "back": back, "answer": body.answer}
                        )
                    ),
                )
            ).output
            score, feedback, graded = round(g.score, 2), g.feedback, True
        except Exception as e:
            feedback = f"Couldn't grade this automatically ({error_message(e)}). Pick the rating yourself."
            score = -1.0
    elif body.answer.strip():
        feedback = "There's no answer to compare with yet. Pick the rating yourself."
        score = -1.0
    return {
        "back": back or NO_ANSWER_YET,
        "has_back": bool(back),
        "score": score if score >= 0 else None,
        "graded": graded,
        "feedback": feedback,
        "suggested": fsrs.suggest(score) if score >= 0 else None,
        "intervals": fsrs.preview(card),
    }


class RateIn(BaseModel):
    rating: Literal["again", "hard", "good", "easy"]
    response: str = Field(default="", max_length=4000)
    grade: float | None = Field(default=None, ge=0, le=1)


@router.post("/review/{card_id}/rate")
async def rate(card_id: str, body: RateIn, db: DB, rt: RT) -> dict[str, Any]:
    try:
        async with db.write() as c:
            out = fsrs.rate(c, card_id, body.rating, response=body.response, grade=body.grade)
            out["remaining"] = fsrs.count_due(c)
    except KeyError:
        raise HTTPException(404, "no such card") from None
    rt.bus.publish("review.changed")
    rt.bus.publish("habit.changed")
    return out


class NewCardIn(BaseModel):
    annotation_id: str


@router.post("/review/cards", status_code=201)
async def add_card(body: NewCardIn, db: DB, rt: RT) -> dict[str, Any]:
    """ "Add to review" on a highlight: front = the quote + "Explain this"; back = your note or the thread's answer."""
    async with db.write() as c:
        r = c.execute(
            "SELECT id, paper_id, page, quote_exact, note_md FROM annotations WHERE id = ? AND kind NOT IN ('thread', 'question')",
            (body.annotation_id,),
        ).fetchone()  # pins (an Ask thread's, a question's) aren't highlights: no card from them
        if r is None:
            raise HTTPException(404, "no such highlight")
        if not (r[3] or "").strip():
            raise HTTPException(422, "only a text highlight can become a review card")
        # one card per highlight: a Confusing highlight already made one when it was saved
        have = c.execute("SELECT id FROM review_cards WHERE annotation_id = ? LIMIT 1", (r[0],)).fetchone()
        if have is not None:
            return {"id": have[0], "created": False}
        cid = fsrs.create(
            c,
            source_kind="manual",
            source_id=r[0],
            front=card_front(r[3]),
            back=(r[4] or "").strip(),
            paper_id=r[1],
            page=(r[2] or 0) + 1,
            annotation_id=r[0],
        )
    rt.bus.publish("review.changed")
    return {"id": cid, "created": cid is not None}


def card_front(quote: str) -> str:
    q = " ".join(quote.split())
    q = q if len(q) <= 400 else q[:397].rsplit(" ", 1)[0] + "…"
    return f"“{q}”\n\nExplain this."
