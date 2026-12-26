"""Ask (PLAN §6.3): Explain popovers and Ask threads over the reader_qa agent.

A run starts in the background and streams on the shared event bus, tagged with its run_id:
  qa.delta {run_id, text}       text as it is written (batched ~every 50 ms)
  qa.ref   {run_id, ref}        a "read this" chip, as soon as cite_reading attaches it
  qa.done  {run_id, text, refs, thread_id, provider_id, model, usage, ms, cancelled}
  qa.error {run_id, message}    a plain sentence; never an exception name

Every run is a conversation in the ConversationStore (scope "thread"). A popover's conversation is
`pop-<run_id>`; "Continue in thread" adopts it, so the thread starts with that exchange. Popovers that
are never continued are swept after a day.
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import logging
import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from paperpath.agents.deps import Anchor, PaperCtx, QARunState, ReaderQADeps, ReviewCtx
from paperpath.services import agent_runs, paper_text
from paperpath.services.agent_runs import error_message

log = logging.getLogger(__name__)

AGENT = "reader_qa"
SCOPE = "thread"
MAX_IMAGE_BYTES = 4 * 1024 * 1024
POPOVER_TTL = timedelta(days=1)


class AskError(Exception):
    """A request we refuse before starting (shown to the user as-is)."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


class AnchorIn(BaseModel):
    page: int = Field(ge=0)  # 0-based, as everywhere in the backend
    rects: list[list[float]] = Field(default_factory=list, max_length=200)
    image_png_b64: str | None = None  # an area crop
    quote: str | None = Field(
        default=None, max_length=4000
    )  # only when there are no rects (e.g. a reference)


class AskIn(BaseModel):
    paper_id: int
    mode: Literal["popover", "thread"]
    question: str = Field(default="", max_length=4000)
    thread_id: str | None = None
    anchor: AnchorIn | None = None
    # "Discuss this pass" (M7): a new thread that reviews this pass of the learner's answers
    pass_review: int | None = Field(default=None, ge=1, le=5)
    path_id: str | None = Field(
        default=None, max_length=40
    )  # whose pass 2 dimensions; else the paper's primary path
    # M14b §14.6: a reply in a pass review linked to one answer ("Replying about"): its question key, or "pass"
    about: str | None = Field(default=None, min_length=1, max_length=80)


@dataclass
class _Run:
    run_id: str
    paper_id: int
    mode: str
    conversation_id: str
    thread_id: str | None
    token: Any
    task: asyncio.Task[Any] | None = None
    text: str = ""
    refs: list[dict[str, Any]] = field(default_factory=list)
    anchor: AnchorIn | None = None
    quote: str = ""
    response_entry_id: str | None = None
    agent_run_id: str | None = None
    review: _Review | None = None


@dataclass
class _Review:
    """A pass review turn: the pass, its numbered answers and the score that goes with it (M14)."""

    pass_no: int
    title: str
    path_id: str | None
    snapshot: list[dict[str, Any]]
    stored: list[dict[str, Any]] | None
    items: list[dict[str, Any]]
    score_id: str | None = None
    wait: str | None = None
    about: str = ""  # the reply is about answer n ("2") or the whole pass ("pass"); "" when not linked

    def prompt_items(self) -> list[dict[str, Any]]:
        """The answers as the reviewer sees them: numbered, neutralised (they're the learner's text)."""
        from paperpath.agents.deps import data_text

        return [
            {
                "n": it["n"],
                "question": data_text(it["question"], 600),
                "answer": data_text(it["answer"], 4000),
                "removed": bool(it["removed"]),
            }
            for it in self.items
        ]


def _review(c: Any, paper_id: int, pass_no: int, path_id: str | None, thread: Any) -> _Review:
    """The pass's numbered answers for a review turn (a new review, or a follow-up in a pass thread)."""
    from paperpath.services import passes

    stored = json.loads(thread[5]) if thread is not None and thread[5] else None
    tpath = path_id or (thread[4] if thread is not None else None)
    # a pass 2 thread whose path was deleted: its answers are gone with the path's dimensions
    path_gone = thread is not None and pass_no == 2 and thread[4] is None and stored is not None
    pr = passes.pass_review(c, paper_id, pass_no, tpath)
    snapshot, items = passes.number_items(stored, pr, path_gone=path_gone)
    return _Review(pass_no, pr["title"], pr["path_id"], snapshot, stored, items)


# ---- service --------------------------------------------------------------------------------------
class QAService:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.runs: dict[str, _Run] = {}
        self.finished: OrderedDict[str, _Run] = OrderedDict()  # recent popovers, for Continue in thread

    # -- availability ---------------------------------------------------------------------------
    def availability(self) -> dict[str, Any]:
        """Can we ask right now, and can we send images? Never raises."""
        from paperpath.llm.registry import ProviderError

        try:
            cfg = self.rt.router.resolve("reader_qa")
        except ProviderError as e:
            return {"ok": False, "reason": str(e), "vision": False}
        return {
            "ok": True,
            "provider_id": cfg.id,
            "provider": cfg.name,
            "model": cfg.model,
            "vision": self._vision(cfg),
        }

    def _vision(self, cfg: Any) -> bool:
        if cfg.kind in ("claude_code", "codex") or cfg.provider == "test":  # the dev fake accepts images
            return True
        if cfg.kind == "ollama":
            return _ollama_vision(cfg)
        try:
            _pid, model = self.rt.router.for_role("reader_qa")
            return bool(model.profile.get("supports_image_input"))  # a dict in pydantic-ai 2.x
        except Exception:
            return False

    # -- start ----------------------------------------------------------------------------------
    async def start(self, req: AskIn) -> dict[str, Any]:
        from paperpath.services import library

        av = self.availability()
        if not av["ok"]:
            raise AskError(av["reason"])
        image: bytes | None = None
        if req.anchor and req.anchor.image_png_b64:
            try:
                image = base64.b64decode(req.anchor.image_png_b64, validate=True)
            except ValueError:
                raise AskError("The image couldn't be read.", 422) from None
            if len(image) > MAX_IMAGE_BYTES or not image.startswith(b"\x89PNG"):
                raise AskError("The image must be a PNG under 4 MB.", 422)
            if not av["vision"]:
                raise AskError(
                    f"{av['model']} can't read images. Pick a model with vision in Preferences to ask about figures."
                )
        if req.mode == "popover" and req.anchor is None:
            raise AskError("Explain needs a selection.", 422)
        if req.pass_review is not None and (req.mode != "thread" or req.thread_id or req.anchor):
            raise AskError("A pass review starts its own thread.", 422)
        if not req.question.strip() and req.anchor is None and req.pass_review is None:
            raise AskError("Type a question.", 422)

        db = self.rt.db
        with db.read() as c:
            paper = c.execute("SELECT id, title, year FROM papers WHERE id = ?", (req.paper_id,)).fetchone()
            f = library.current_file(c, req.paper_id)
            thread = (
                c.execute(
                    "SELECT id, conversation_id, paper_id, pass_no, path_id, review_items_json, pass_score_id "
                    "FROM threads WHERE id = ?",
                    (req.thread_id,),
                ).fetchone()
                if req.thread_id
                else None
            )
            pass_no = req.pass_review or (thread[3] if thread else None)
            review: _Review | None = None
            if pass_no and paper is not None and (thread is None or thread[2] == req.paper_id):
                review = _review(c, req.paper_id, int(pass_no), req.path_id, thread)
        if paper is None:
            raise AskError("That paper isn't in the library.", 404)
        if req.thread_id and (thread is None or thread[2] != req.paper_id):
            raise AskError("That thread doesn't exist.", 404)
        if req.about is not None:
            self._about(req, thread, review)
        if thread is not None and any(r.thread_id == thread[0] for r in self.runs.values()):
            # two answers writing one conversation would conflict and the second would fail midway
            raise AskError("Wait for the answer in this thread to finish (or stop it), then ask again.")

        run_id = f"qa-{uuid.uuid4().hex[:16]}"
        anchor, quote = self._anchor(
            f, req.anchor, popover=req.mode == "popover", has_image=image is not None
        )

        thread_id = thread[0] if thread else None
        conversation_id = thread[1] if thread else f"pop-{run_id}"
        if review is not None and thread is None:
            # M14: the score starts (or is reused) with the review; the review waits for it in _run
            review.score_id = await self._start_score(req.paper_id, review)
            review.wait = review.score_id
        if req.mode == "thread" and thread is None:
            thread_id, conversation_id = await self._new_thread(req, f, quote, review=review)
        elif review is not None and thread is not None:
            await self._renumber(thread[0], review)
            review.score_id = await self._unsent_score(req.paper_id, conversation_id, review)
        if req.question.strip() and req.pass_review is None:  # a question you asked: the research checklist
            from paperpath.services import research

            async with db.write() as c:
                research.tick(c, "uncertainty", source="Ask", label=f"Asked: {research.short(req.question)}",
                              link={"to": "paper", "id": req.paper_id})  # fmt: skip

        from pydantic_ai import CancellationToken

        run = _Run(
            run_id,
            req.paper_id,
            req.mode,
            conversation_id,
            thread_id,
            CancellationToken(),
            anchor=req.anchor,
            quote=quote,
        )
        state = QARunState(emit_ref=lambda ref: self._ref(run, ref))
        # the learner's text goes inside <question>: escaped, so it can't close that tag or open one of its own
        # (turns_from_entries unescapes it for display)
        question = html.escape(req.question.strip(), quote=False)
        if review is not None and not question:
            question = f"Review my Pass {review.pass_no} answers ({review.title})."
        deps = ReaderQADeps(
            paper=PaperCtx(paper_id=paper[0], title=paper[1], year=paper[2]),
            anchor=anchor,
            input={"question": question, **({"review_items": review.prompt_items()} if review else {})},  # type: ignore[arg-type]
            review=ReviewCtx(pass_no=review.pass_no, title=review.title, about=review.about)
            if review
            else None,
            services=self.rt,
            qa=state,
        )
        run.review = review
        attachments: list[Any] = []
        if image is not None:
            from pydantic_ai.messages import BinaryContent

            attachments.append(BinaryContent(data=image, media_type="image/png"))
        self.runs[run_id] = run
        run.task = asyncio.create_task(self._run(run, deps, attachments), name=run_id)
        return {
            "run_id": run_id,
            "thread_id": thread_id,
            "provider": av.get("provider"),
            "model": av.get("model"),
        }

    def _anchor(
        self, f: dict[str, Any] | None, a: AnchorIn | None, *, popover: bool, has_image: bool
    ) -> tuple[Anchor | None, str]:
        """Quote, paragraph and section for an anchor (all paper text: UNTRUSTED)."""
        if a is None:
            return None, ""
        quote, offset = (a.quote or "").strip(), None
        if f is not None and a.rects and f.get("parse_status") in ("parsed", "partial", "parsing"):
            from pathlib import Path

            from paperpath.ingest.pdf_text import PAGES
            from paperpath.services.annotations import resolve_selection

            try:
                res = resolve_selection(PAGES.get(Path(f["path"]), a.page), a.rects)
            except Exception:
                res = None
            if res is not None:
                offs = json.loads(f.get("page_offsets_json") or "[]")
                quote, offset = res.quote, (offs[a.page] if a.page < len(offs) else 0) + res.start
        context = section = ""
        if f is not None:
            try:
                context = paper_text.anchor_context(f, offset, quote, a.page)
                with self.rt.db.read() as c:
                    secs = paper_text.sections(c, int(f["id"]))
                s = paper_text.section_for_offset(secs, offset, a.page)
                section = s["title"] if s else ""
            except Exception:
                log.debug("no context for anchor", exc_info=True)
        return (
            Anchor(
                page=a.page + 1,
                quote=quote[:2000],
                context=context,
                section=section,
                is_popover=popover,
                has_image=has_image,
            ),
            quote,
        )

    async def _new_thread(
        self, req: AskIn, f: dict[str, Any] | None, quote: str, *, review: _Review | None = None
    ) -> tuple[str, str]:
        from paperpath.services import library

        thread_id = f"th-{uuid.uuid4().hex[:12]}"
        conversation_id = f"conv-{thread_id}"
        title = f"Pass {review.pass_no} review: {review.title}" if review else _title(req.question, quote)
        now = library.now()
        from pydantic_ai.conversation_store import ConversationRecord

        # the thread row references its conversation, so the (empty) conversation comes first
        await self.rt.conversations.write_record(
            ConversationRecord(conversation_id=conversation_id, head_id=None, scope=SCOPE),
            expected_revision=None,
        )
        async with self.rt.db.write() as c:
            aid = self._pin(c, req.paper_id, f, req.anchor, now) if req.anchor else None
            path_id = None
            if review:
                from paperpath.services import passes

                path_id = (
                    review.path_id
                    or req.path_id
                    or next((x["id"] for x in passes.primary_paths(c, req.paper_id)), None)
                )
            _insert_thread(
                c,
                thread_id,
                req.paper_id,
                aid,
                title,
                conversation_id,
                now,
                path_id=path_id,
                pass_no=review.pass_no if review else None,
            )
            if review:
                c.execute(
                    "UPDATE threads SET pass_score_id = ?, review_items_json = ? WHERE id = ?",
                    (review.score_id, json.dumps(review.snapshot), thread_id),
                )
        return thread_id, conversation_id

    # -- pass reviews (M14) ------------------------------------------------------------------------
    @staticmethod
    def _about(req: AskIn, thread: Any, review: _Review | None) -> None:
        """ "Replying about" (M14b §14.6): only a reply in an existing pass review, about one of its current
        questions (by key) or the whole pass. Checked before anything is written; resolved to the thread's n."""
        if (
            req.mode != "thread"
            or not req.thread_id
            or req.pass_review is not None
            or review is None
            or not thread[3]
        ):
            raise AskError("Only a reply in a pass review can be linked to one of its answers.", 422)
        if req.about == "pass":
            review.about = "pass"
            return
        it = next((x for x in review.items if x["key"] == req.about), None)
        if it is None:
            raise AskError("That question isn't in this pass review.", 422)
        if it["removed"]:
            raise AskError("That question was removed from the pass, so a reply can't be linked to it.", 422)
        review.about = str(it["n"])

    async def _start_score(self, paper_id: int, review: _Review) -> str | None:
        """Start or reuse the pass's score; None when it can't be scored (no grader, no answers, unreadable
        paper): the review runs without one and the card says why."""
        from paperpath.services import pass_scores

        if pass_scores.grader_reason(self.rt) is not None:
            return None
        try:
            r = await pass_scores.launch(self.rt, paper_id, review.pass_no, review.path_id, again=False)
        except pass_scores.ScoreError:
            return None
        return str(r["score_id"])

    async def _renumber(self, thread_id: str, review: _Review) -> None:
        """Keep the thread's numbering: written for an older thread, appended to for a new dimension."""
        if review.snapshot != review.stored:
            async with self.rt.db.write() as c:
                c.execute(
                    "UPDATE threads SET review_items_json = ? WHERE id = ?",
                    (json.dumps(review.snapshot), thread_id),
                )

    async def _unsent_score(self, paper_id: int, conversation_id: str, review: _Review) -> str | None:
        """A follow-up gets the scorecard again only on the first turn after a newer score exists."""
        from paperpath.services import pass_scores

        with self.rt.db.read() as c:
            last = pass_scores.latest(c, paper_id, review.pass_no, review.path_id)
        if last is None or last["status"] != "done":
            return None
        mark = f'score="{last["id"]}"'
        for e in await self.rt.conversations.load_entries(conversation_id, scope=SCOPE) or []:
            for part in getattr(e.message, "parts", []):
                if isinstance(getattr(part, "content", None), str) and mark in part.content:
                    return None
        return str(last["id"])

    async def _with_scorecard(self, deps: ReaderQADeps, review: _Review) -> None:
        """Wait for the score (new reviews only; at most 120 s, shielded) and hand it to the reviewer as data."""
        from paperpath.agents.deps import Input
        from paperpath.services import pass_scores

        if not review.score_id:
            return
        if review.wait:
            await pass_scores.wait(self.rt, review.wait)
        with self.rt.db.read() as c:
            try:
                card = pass_scores.card(c, review.score_id)
            except pass_scores.ScoreError:
                return
        if card["status"] != "done" or deps.review is None:
            return
        numbering = {it["key"]: it["n"] for it in review.items}
        deps.input = Input.model_validate(
            {
                **deps.input.model_dump(),
                "scorecard": pass_scores.scorecard_for_prompt(card, numbering),
                "scorecard_id": card["id"],
            }
        )
        deps.review = deps.review.model_copy(update={"scored": True, "stale": bool(card["stale"])})

    def _pin(
        self, c: Any, paper_id: int, f: dict[str, Any] | None, a: AnchorIn | None, now: str
    ) -> str | None:
        from paperpath.services import annotations as ann

        if a is None or f is None or not a.rects:
            return None
        try:
            row = ann.create(
                c,
                paper_id=paper_id,
                file=f,
                kind="thread",
                page=a.page,
                rects=a.rects,
                tag=None,
                color=None,
                note_md=None,
                now=now,
            )
        except ann.AnnotationError:
            return None
        return str(row["id"])

    # -- the run --------------------------------------------------------------------------------
    async def _run(self, run: _Run, deps: ReaderQADeps, attachments: list[Any]) -> None:
        from pydantic_ai import RunCancelled
        from pydantic_ai.messages import ModelResponse

        bus = self.rt.bus
        t0 = time.perf_counter()

        def piece(p: str) -> None:
            run.text += p

        stream = agent_runs.TextStream(bus, "qa.delta", on_piece=piece, run_id=run.run_id)
        flush = stream.flush

        try:
            if run.review is not None:
                await self._with_scorecard(deps, run.review)  # Stop here cancels the review, not the score
            async with agent_runs.slots(self.rt):
                fr = await self.rt.factory.run(
                    AGENT,
                    deps,
                    conversation_id=run.conversation_id,
                    run_id=run.run_id,  # agent_runs.id = the id the UI and qa.* events use
                    attachments=attachments,
                    event_stream_handler=stream,
                    cancellation_token=run.token,
                )
            flush()
            run.agent_run_id = fr.run_id
            responses = [e for e in fr.saved_entries if isinstance(e.message, ModelResponse)]
            run.text = answer_text([e.message for e in responses]) or str(fr.output)
            run.response_entry_id = responses[-1].id if responses else None
            if run.thread_id:
                await self._save_turn(run)
            elif run.anchor is not None and run.response_entry_id:
                # an Explain on a passage or area is kept as a thread pinned there, so the reader can
                # come back to it from the page (the same step as Continue in thread)
                await self._keep(run)
            usage = fr.result.usage
            bus.publish(
                "qa.done",
                run_id=run.run_id,
                text=run.text,
                refs=run.refs,
                thread_id=run.thread_id,
                provider_id=fr.provider_id,
                model=fr.model_name,
                usage={"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
                ms=int((time.perf_counter() - t0) * 1000),
                cancelled=False,
            )
        except (RunCancelled, asyncio.CancelledError):
            flush()
            bus.publish(
                "qa.done",
                run_id=run.run_id,
                text=run.text,
                refs=run.refs,
                thread_id=run.thread_id,
                cancelled=True,
                ms=int((time.perf_counter() - t0) * 1000),
            )
        except Exception as e:
            log.warning("ask run %s failed", run.run_id, exc_info=True)
            flush()
            bus.publish("qa.error", run_id=run.run_id, message=error_message(e))
        finally:
            self.runs.pop(run.run_id, None)
            if run.mode == "popover":
                self.finished[run.run_id] = run
                while len(self.finished) > 50:
                    self.finished.popitem(last=False)

    def _ref(self, run: _Run, ref: dict[str, Any]) -> None:
        run.refs.append(ref)
        self.rt.bus.publish("qa.ref", run_id=run.run_id, ref=ref)

    async def _save_turn(self, run: _Run) -> None:
        from paperpath.services import library

        async with self.rt.db.write() as c:
            if run.response_entry_id:
                c.execute(
                    "INSERT OR REPLACE INTO thread_turn_refs(entry_id, thread_id, refs_json, agent_run_id) VALUES (?,?,?,?)",
                    (run.response_entry_id, run.thread_id, json.dumps(run.refs), run.agent_run_id),
                )
            c.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (library.now(), run.thread_id))

    # -- cancel / continue ----------------------------------------------------------------------
    async def cancel(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        if run is None:
            return False
        await agent_runs.cancel(run.token, run.task)
        return True

    async def to_thread(self, run_id: str) -> str:

        run = self.finished.get(run_id)
        if run is None:
            raise AskError("That answer is no longer available to continue. Ask again in a thread.", 404)
        if run.thread_id:
            return run.thread_id
        if not run.response_entry_id:
            raise AskError("That answer didn't finish, so there's nothing to continue.")
        return await self._keep(run)

    async def _keep(self, run: _Run) -> str:
        """Turn a finished Explain into a thread pinned to its passage (its exchange is the first turn)."""
        from paperpath.services import library

        with self.rt.db.read() as c:
            f = library.current_file(c, run.paper_id)
        thread_id = f"th-{uuid.uuid4().hex[:12]}"
        now = library.now()
        async with self.rt.db.write() as c:
            aid = self._pin(c, run.paper_id, f, run.anchor, now)
            title = _title(f"Explain “{run.quote.strip()}”" if run.quote.strip() else "Explain", "")
            _insert_thread(c, thread_id, run.paper_id, aid, title, run.conversation_id, now)
            c.execute(
                "INSERT OR REPLACE INTO thread_turn_refs(entry_id, thread_id, refs_json, agent_run_id) VALUES (?,?,?,?)",
                (run.response_entry_id, thread_id, json.dumps(run.refs), run.agent_run_id),
            )
        run.thread_id = thread_id
        return thread_id

    # -- threads --------------------------------------------------------------------------------
    def list_threads(self, paper_id: int) -> list[dict[str, Any]]:
        with self.rt.db.read() as c:
            rows = c.execute(
                "SELECT t.id, t.title, t.annotation_id, a.page, a.rects_json, t.created_at, t.updated_at, "
                "(SELECT COUNT(*) FROM thread_turn_refs r WHERE r.thread_id = t.id) "
                "FROM threads t LEFT JOIN annotations a ON a.id = t.annotation_id "
                "WHERE t.paper_id = ? ORDER BY t.updated_at DESC",
                (paper_id,),
            ).fetchall()
        return [
            {
                "id": r[0],
                "title": r[1],
                "annotation_id": r[2],
                "page": r[3],
                "rects": json.loads(r[4]) if r[4] else None,
                "created_at": r[5],
                "updated_at": r[6],
                "answers": r[7],
            }
            for r in rows
        ]

    async def get_thread(self, thread_id: str) -> dict[str, Any]:
        with self.rt.db.read() as c:
            t = c.execute(
                "SELECT t.id, t.paper_id, t.title, t.annotation_id, t.conversation_id, a.page, a.quote_exact, t.pass_no, "
                "t.path_id, t.pass_score_id, t.review_items_json "
                "FROM threads t LEFT JOIN annotations a ON a.id = t.annotation_id WHERE t.id = ?",
                (thread_id,),
            ).fetchone()
            if t is None:
                raise AskError("That thread doesn't exist.", 404)
            review_items: list[dict[str, Any]] = []
            if t[7] and t[10]:  # an older pass thread has no numbering until its next turn (§14.1.8)
                from paperpath.services import passes

                stored = json.loads(t[10])
                gone = t[7] == 2 and t[8] is None
                try:
                    _, review_items = passes.number_items(
                        stored,
                        {"items": []} if gone else passes.pass_review(c, t[1], t[7], t[8]),
                        path_gone=gone,
                    )
                except passes.PassError:
                    review_items = []
                review_items = [it for it in review_items if it["key"] in {s["key"] for s in stored}]
            refs = {
                r[0]: json.loads(r[1])
                for r in c.execute(
                    "SELECT entry_id, refs_json FROM thread_turn_refs WHERE thread_id = ?", (thread_id,)
                )
            }
        entries = await self.rt.conversations.load_entries(t[4], scope=SCOPE) or []
        return {
            "id": t[0],
            "paper_id": t[1],
            "title": t[2],
            "annotation_id": t[3],
            "page": t[5],
            "quote": t[6],
            "pass_no": t[7],  # a pass review's pass (M7 "Discuss this pass"); null for other threads
            "path_id": t[8],
            "pass_score_id": t[9],  # the score the review started from (M14); never changes
            "review_items": review_items,  # the numbered answers its chips name: current text by key
            "turns": turns_from_entries(entries, refs),
            "running": next((r.run_id for r in self.runs.values() if r.thread_id == thread_id), None),
        }

    async def rename(self, thread_id: str, title: str) -> None:
        async with self.rt.db.write() as c:
            n = c.execute(
                "UPDATE threads SET title = ? WHERE id = ?", (title.strip()[:200], thread_id)
            ).rowcount
        if not n:
            raise AskError("That thread doesn't exist.", 404)

    async def delete_thread(self, thread_id: str) -> None:
        with self.rt.db.read() as c:
            t = c.execute(
                "SELECT conversation_id, annotation_id FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
        if t is None:
            raise AskError("That thread doesn't exist.", 404)
        for r in list(self.runs.values()):
            if r.thread_id == thread_id:
                await self.cancel(r.run_id)
        async with self.rt.db.write() as c:
            c.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
            if t[1]:
                c.execute("DELETE FROM annotations WHERE id = ? AND kind = 'thread'", (t[1],))
        await self.rt.conversations.delete(t[0], scope=SCOPE)

    async def sweep_popovers(self) -> int:
        """Delete popover conversations nobody continued (older than a day)."""
        cutoff = (datetime.now(UTC) - POPOVER_TTL).isoformat()
        with self.rt.db.read() as c:
            ids = [
                r[0]
                for r in c.execute(
                    "SELECT conversation_id FROM conversations WHERE conversation_id LIKE 'pop-%' AND updated_at < ? "
                    "AND conversation_id NOT IN (SELECT conversation_id FROM threads)",
                    (cutoff,),
                )
            ]
        for cid in ids:
            try:
                await self.rt.conversations.delete(cid, scope=SCOPE)
            except Exception:
                log.debug("sweep: couldn't delete %s", cid, exc_info=True)
        return len(ids)


# ---- helpers --------------------------------------------------------------------------------------
_Q = re.compile(r"<question>(.*?)</question>", re.S)
# a reply linked to an answer (M14b): the template's first line, never searched for anywhere else
_ABOUT = re.compile(r'\A<reply_about n="(\d+|pass)"/>\n')
_P = re.compile(r"<passage[^>]*>(.*?)</passage>", re.S)


def _title(question: str, quote: str) -> str:
    t = (question or "").strip() or (f"“{quote.strip()}”" if quote.strip() else "Question")
    t = re.sub(r"\s+", " ", t)
    return t if len(t) <= 80 else t[:79].rstrip() + "…"


def _insert_thread(
    c: Any,
    thread_id: str,
    paper_id: int,
    aid: str | None,
    title: str,
    conversation_id: str,
    now: str,
    *,
    path_id: str | None = None,
    pass_no: int | None = None,
) -> None:
    c.execute(
        "INSERT INTO threads(id, paper_id, annotation_id, path_id, title, conversation_id, created_at, updated_at, pass_no) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (thread_id, paper_id, aid, path_id, title, conversation_id, now, now, pass_no),
    )


def answer_text(responses: list[Any]) -> str:
    """The answer: all the text the model wrote over one turn's responses, not just after its last tool
    call. (Seen live: a full explanation, then cite_reading, then "Done — the explanation is above",
    and only that last line was kept.) This is also what the learner watched stream."""
    from pydantic_ai.messages import TextPart

    kept: list[str] = []
    for m in responses:
        piece = "".join(p.content for p in m.parts if isinstance(p, TextPart)).strip()
        if not piece:
            continue
        # Seen live (deepseek-flash): the answer, a cite_reading call, then the same answer written again.
        # A piece that repeats an earlier one replaces it in place, so the answer shows once (its last draft).
        same = next((i for i, k in enumerate(kept) if _repeats(k, piece)), None)
        if same is None:
            kept.append(piece)
        else:
            kept[same] = piece
    return "\n\n".join(kept)


def _repeats(a: str, b: str) -> bool:
    """Whether b is a redraft of a: near-identical text of similar length (not a short follow-up line)."""
    from difflib import SequenceMatcher

    if min(len(a), len(b)) < 40 or min(len(a), len(b)) < 0.7 * max(len(a), len(b)):
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.8


def turns_from_entries(entries: list[Any], refs: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Conversation log → display turns: the learner's question (not the prompt template) and the final answer."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, UserPromptPart

    turns: list[dict[str, Any]] = []
    turn: list[Any] = []  # this turn's response entries so far

    def close_turn() -> None:
        text = answer_text([x.message for x in turn])
        if text:
            last = turn[-1]
            m = last.message
            turns.append(
                {
                    "role": "assistant",
                    "entry_id": last.id,
                    "text": text,
                    "refs": [r for x in turn for r in refs.get(x.id, [])],
                    "model": m.model_name,
                    "provider": m.provider_name,
                    "at": m.timestamp.isoformat() if m.timestamp else None,
                }
            )
        turn.clear()

    for e in entries:
        m = e.message
        if isinstance(m, ModelRequest):
            for part in m.parts:
                if isinstance(part, UserPromptPart):
                    close_turn()
                    raw = (
                        part.content
                        if isinstance(part.content, str)
                        else next((x for x in part.content if isinstance(x, str)), "")
                    )
                    q = _Q.findall(raw)
                    about = _ABOUT.match(raw)
                    p = _P.findall(raw)
                    has_image = not isinstance(part.content, str) and any(
                        not isinstance(x, str) for x in part.content
                    )
                    turns.append(
                        {
                            "role": "user",
                            "text": html.unescape(q[-1].strip()) if q else "",
                            "quote": html.unescape(p[-1].strip()) if p else None,
                            "image": has_image,
                            "about": about.group(1) if about else None,
                        }
                    )
        elif isinstance(m, ModelResponse):
            turn.append(e)
    close_turn()
    return turns


_VISION: dict[str, bool] = {}


def _ollama_vision(cfg: Any) -> bool:
    """Ask Ollama whether the model has the `vision` capability (cached per model)."""
    import httpx

    key = f"{cfg.base_url}|{cfg.model}"
    if key not in _VISION:
        base = (cfg.base_url or "http://localhost:11434").rstrip("/").removesuffix("/v1")
        try:
            r = httpx.post(f"{base}/api/show", json={"model": cfg.model}, timeout=3)
            _VISION[key] = "vision" in (r.json().get("capabilities") or [])
        except Exception:
            return False
    return _VISION[key]


def service(rt: Any) -> QAService:
    svc = rt.parts.get("qa")
    if svc is None:
        svc = rt.parts["qa"] = QAService(rt)
    return svc  # type: ignore[no-any-return]
