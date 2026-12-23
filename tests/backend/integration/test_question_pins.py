"""M13: question marks on the page (docs/phases/M13.md §13.4), through the API on the fixture PDFs."""

from __future__ import annotations

from pathlib import Path

from tests.backend.integration.test_library_reader import lib_client, pdfs, upload, wait_idle  # noqa: F401

from paperpath.ingest.pdf_text import extract


def _rects(pdf: Path, page: int, text: str, length: int | None = None) -> list[list[float]]:
    p = extract(pdf).pages[page]
    s = p.text.index(text)
    return p.span_box(s, s + (length or len(text)))


def _find_page(pdf: Path, text: str) -> int:
    return next(i for i, p in enumerate(extract(pdf).pages) if text in p.text)


def _paper(client, pdfs) -> int:  # noqa: F811
    pid = upload(client, pdfs["gridpool"])["imported"][0]["paper_id"]
    wait_idle(client)
    return int(pid)


GRID = "GridPool divides every region of interest into a 7 by 7 grid"


def _ask(client, pid: int, text: str, *, anchor=None, annotation_id=None, kind="question"):
    body = {"kind": kind, "text": text, "source_paper_id": pid}
    if anchor is not None:
        body["anchor"] = anchor
    if annotation_id is not None:
        body["annotation_id"] = annotation_id
    return client.post("/api/research-items", json=body)


def _groups(client, pid: int) -> list[dict]:
    r = client.get(f"/api/papers/{pid}/question-pins")
    assert r.status_code == 200, r.text
    return r.json()


def _db(client):
    return client.app.app.state.runtime.db


def test_save_add_another_and_delete(lib_client, pdfs):  # noqa: F811
    pid = _paper(lib_client, pdfs)
    pg = _find_page(pdfs["gridpool"], GRID)
    anchor = {"page": pg, "rects": _rects(pdfs["gridpool"], pg, GRID)}
    r = _ask(lib_client, pid, "Why a 7 by 7 grid?", anchor=anchor)
    assert r.status_code == 201, r.text
    first = r.json()["id"]
    it = lib_client.get(f"/api/research-items/{first}").json()
    assert it["quote"].startswith("GridPool divides every region of interest into a 7 by 7")  # resolved text
    assert it["annotation_id"] and it["page0"] == pg and it["source"]["label"] == f"Reading, p. {pg + 1}"
    # the pin is not a highlight: never listed with the paper's annotations
    assert all(a["kind"] != "question" for a in lib_client.get(f"/api/papers/{pid}/annotations").json())
    [g] = _groups(lib_client, pid)
    assert (
        g["group_id"] == it["annotation_id"] and g["page0"] == pg and [i["id"] for i in g["items"]] == [first]
    )

    # Add another question: an independent item on the same pin
    second = _ask(
        lib_client, pid, "Try 14 by 14", annotation_id=it["annotation_id"], kind="experiment"
    ).json()["id"]
    [g] = _groups(lib_client, pid)
    assert [i["id"] for i in g["items"]] == [first, second]
    listed = lib_client.get(f"/api/research-items?paper_id={pid}").json()["items"]
    assert {first, second} <= {i["id"] for i in listed}
    lib_client.patch(f"/api/research-items/{second}", json={"text": "Try a 14 by 14 grid"})
    assert lib_client.get(f"/api/research-items/{first}").json()["text"] == "Why a 7 by 7 grid?"

    # deleting one keeps the pin; deleting the last removes it
    assert lib_client.delete(f"/api/research-items/{first}").status_code == 200
    [g] = _groups(lib_client, pid)
    assert [i["id"] for i in g["items"]] == [second]
    lib_client.delete(f"/api/research-items/{second}")
    assert _groups(lib_client, pid) == []
    with _db(lib_client).read() as c:
        assert c.execute("SELECT count(*) FROM annotations WHERE kind = 'question'").fetchone()[0] == 0


def test_overlapping_passages_are_one_mark_and_separate_ones_two(lib_client, pdfs):  # noqa: F811
    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    a = _ask(lib_client, pid, "First", anchor={"page": pg, "rects": _rects(pdf, pg, GRID)}).json()["id"]
    longer = "GridPool divides every region of interest into a 7 by 7 grid and max-pools the features"
    b = _ask(lib_client, pid, "Second", anchor={"page": pg, "rects": _rects(pdf, pg, longer)}).json()["id"]
    other = "The pooled features feed two sibling heads"
    po = _find_page(pdf, other)
    c3 = _ask(lib_client, pid, "Third", anchor={"page": po, "rects": _rects(pdf, po, other)}).json()["id"]
    gs = _groups(lib_client, pid)
    assert len(gs) == 2
    merged = next(g for g in gs if {i["id"] for i in g["items"]} == {a, b})
    pin_a = lib_client.get(f"/api/research-items/{a}").json()["annotation_id"]
    assert merged["group_id"] == pin_a  # keyed by the older pin, whatever the ids sort as
    assert any([i["id"] for i in g["items"]] == [c3] for g in gs)


def test_selection_tails_touching_the_next_line_do_not_merge():
    from paperpath.services.question_pins import rects_overlap

    line1 = [[72.0, 700.0, 300.0, 710.0]]
    line2 = [[72.0, 687.0, 300.0, 697.0]]
    tall_tail = [[72.0, 696.0, 300.0, 712.0]]  # a raw selection box reaching 1 pt into line 2
    assert not rects_overlap(line2, tall_tail)
    assert rects_overlap(line1, tall_tail)
    assert not rects_overlap(line1, [[400.0, 700.0, 500.0, 710.0]])  # same line, apart sideways


def test_dropped_hidden_and_answered_tick(lib_client, pdfs):  # noqa: F811
    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    a = _ask(lib_client, pid, "A", anchor={"page": pg, "rects": _rects(pdf, pg, GRID)}).json()["id"]
    pin = lib_client.get(f"/api/research-items/{a}").json()["annotation_id"]
    b = _ask(lib_client, pid, "B", annotation_id=pin).json()["id"]
    lib_client.patch(f"/api/research-items/{a}", json={"status": "answered"})
    [g] = _groups(lib_client, pid)
    assert not g["answered"]  # one of two
    lib_client.patch(f"/api/research-items/{b}", json={"status": "dropped"})
    [g] = _groups(lib_client, pid)
    assert [i["id"] for i in g["items"]] == [a] and g["answered"]
    lib_client.patch(f"/api/research-items/{a}", json={"status": "dropped"})
    assert _groups(lib_client, pid) == []  # no visible question: no mark


def test_pins_are_kept_out_of_everything_else(lib_client, pdfs):  # noqa: F811
    from paperpath.agents.capabilities.reader import annotations_text
    from paperpath.services.export import notes_markdown

    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    boot = lib_client.get(f"/api/papers/{pid}/reader").json()
    fid = boot["file"]["id"]
    pg = _find_page(pdf, GRID)
    iid = _ask(lib_client, pid, "Why?", anchor={"page": pg, "rects": _rects(pdf, pg, GRID)}).json()["id"]
    pin = lib_client.get(f"/api/research-items/{iid}").json()["annotation_id"]
    # an Ask thread's pin too (the PDF export used to include those)
    rt = lib_client.app.app.state.runtime
    with rt.db.read() as c:
        f = dict(zip([d[0] for d in c.execute("SELECT * FROM paper_files WHERE id = ?", (fid,)).description],
                     c.execute("SELECT * FROM paper_files WHERE id = ?", (fid,)).fetchone(), strict=True))  # fmt: skip
    import asyncio

    from paperpath.services import annotations as ann

    async def thread_pin():
        async with rt.db.write() as c:
            ann.create(c, paper_id=pid, file=f, kind="thread", page=pg, rects=_rects(pdf, pg, "The pooled features"),
                       tag=None, color=None, note_md=None, now="2026-12-23T00:00:00+00:00")  # fmt: skip

    asyncio.run(thread_pin())
    lib_client.post(
        f"/api/files/{fid}/annotations",
        json={"page": pg, "rects": _rects(pdf, pg, "GridPool divides"), "tag": "key"},
    )

    assert lib_client.get(f"/api/papers/{pid}/reader").json()["annotation_count"] == 1
    out = lib_client.post(f"/api/files/{fid}/export").json()
    assert out["count"] == 1  # only the highlight
    with rt.db.read() as c:
        md = notes_markdown(c, pid)
    assert "Why?" not in md and md.count("GridPool divides") >= 1
    assert annotations_text(rt, pid).count("- page") == 1
    assert lib_client.post("/api/review/cards", json={"annotation_id": pin}).status_code == 404
    # the generic annotation endpoints don't touch a question pin
    assert (
        lib_client.patch(f"/api/files/{fid}/annotations/{pin}", json={"tag": "confusing"}).status_code == 404
    )
    assert lib_client.delete(f"/api/files/{fid}/annotations/{pin}").status_code == 404
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
    assert lib_client.post(f"/api/files/{fid}/annotations/{pin}/image", content=png).status_code == 404
    assert len(_groups(lib_client, pid)) == 1


def test_bad_requests(lib_client, pdfs):  # noqa: F811
    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    anchor = {"page": pg, "rects": _rects(pdf, pg, GRID)}
    iid = _ask(lib_client, pid, "Q", anchor=anchor).json()["id"]
    pin = lib_client.get(f"/api/research-items/{iid}").json()["annotation_id"]
    assert _ask(lib_client, pid, "both", anchor=anchor, annotation_id=pin).status_code == 400
    other = upload(lib_client, pdfs["nooutline"])["imported"][0]["paper_id"]
    wait_idle(lib_client)
    assert _ask(lib_client, other, "other paper", annotation_id=pin).status_code == 400
    assert _ask(lib_client, pid, "no text", anchor={"page": pg, "rects": [[0, 0, 4, 4]]}).status_code == 422
    fid = lib_client.get(f"/api/papers/{pid}/reader").json()["file"]["id"]
    hl = lib_client.post(
        f"/api/files/{fid}/annotations", json={"page": pg, "rects": anchor["rects"], "tag": "key"}
    ).json()
    assert _ask(lib_client, pid, "a highlight", annotation_id=hl["id"]).status_code == 400


def _old_question(client, pid: int, quote: str, page1: int) -> str:
    r = client.post(
        "/api/research-items",
        json={"text": "old one", "source_paper_id": pid, "source_key": f"rd:{page1}", "source_quote": quote},
    )
    assert r.status_code == 201
    return r.json()["id"]


def test_old_questions_are_placed_only_when_found_once(lib_client, pdfs):  # noqa: F811
    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    # raw pdf.js-style text: odd spacing, still the same words
    unique = _old_question(
        lib_client, pid, "GridPool divides every  region of interest\ninto a 7 by 7 grid", pg + 1
    )
    missing = _old_question(lib_client, pid, "This sentence is nowhere in the paper at all.", pg + 1)
    pages = extract(pdf).pages
    rep = "Sharing features across regions is the key to fast region-based detection."
    rep_page = next(i for i, p in enumerate(pages) if p.text.count("Sharing features across regions") >= 2) if any(
        p.text.count("Sharing features across regions") >= 2 for p in pages) else None  # fmt: skip
    twice = _old_question(lib_client, pid, rep, (rep_page or 0) + 1) if rep_page is not None else None

    out = lib_client.post(f"/api/papers/{pid}/question-pins/place").json()
    assert out["placed"] == 1
    assert lib_client.get(f"/api/research-items/{unique}").json()["annotation_id"]
    assert not lib_client.get(f"/api/research-items/{missing}").json()["annotation_id"]
    if twice:
        assert not lib_client.get(f"/api/research-items/{twice}").json()["annotation_id"]
    [g] = _groups(lib_client, pid)
    assert g["items"][0]["id"] == unique
    # a second open doesn't search again
    assert lib_client.post(f"/api/papers/{pid}/question-pins/place").json() == {"placed": 0, "not_found": 0}
    # a new file version would: simulate by clearing the tried version
    with _db(lib_client).read() as c:
        tried = c.execute("SELECT pin_tried_sha FROM research_items WHERE id = ?", (missing,)).fetchone()[0]
    assert tried == lib_client.get(f"/api/papers/{pid}/reader").json()["file"]["sha256"]


def test_place_twice_at_once_pins_each_question_once(lib_client, pdfs):  # noqa: F811
    import asyncio

    from paperpath.services import library as lib
    from paperpath.services import question_pins as qp

    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    iid = _old_question(lib_client, pid, GRID, pg + 1)
    rt = lib_client.app.app.state.runtime
    with rt.db.read() as c:
        f = lib.current_file(c, pid)
        todo = qp.unplaced(c, pid, f["sha256"])
    pages = qp.load_pages(Path(f["path"]), int(f["page_count"]), qp.wanted_pages(todo))

    async def both():
        async with rt.db.write() as c:
            one = qp.place(c, paper_id=pid, file=f, todo=todo, pages=pages, now="2026-12-23T00:00:00+00:00")
        async with rt.db.write() as c:  # a second tab that read the same todo list before the first wrote
            two = qp.place(c, paper_id=pid, file=f, todo=todo, pages=pages, now="2026-12-23T00:00:01+00:00")
        return one, two

    one, two = asyncio.run(both())
    assert one["placed"] == 1 and two["placed"] == 0
    with rt.db.read() as c:
        assert c.execute("SELECT count(*) FROM annotations WHERE kind = 'question'").fetchone()[0] == 1
        assert c.execute("SELECT annotation_id FROM research_items WHERE id = ?", (iid,)).fetchone()[0]


def test_place_without_a_parsed_file_does_nothing(lib_client):  # noqa: F811
    import asyncio

    rt = lib_client.app.app.state.runtime

    async def bare() -> int:
        async with rt.db.write() as c:
            cur = c.execute(
                "INSERT INTO papers(title, title_norm, created_at, updated_at) VALUES ('No PDF here', 'no pdf here', "
                "'2026-12-23T00:00:00+00:00', '2026-12-23T00:00:00+00:00')"
            )
            return int(cur.lastrowid or 0)

    pid = asyncio.run(bare())
    _old_question(lib_client, pid, "anything at all here", 1)
    assert lib_client.post(f"/api/papers/{pid}/question-pins/place").json() == {"placed": 0, "not_found": 0}
    with _db(lib_client).read() as c:
        assert (
            c.execute(
                "SELECT pin_tried_sha FROM research_items WHERE source_paper_id = ?", (pid,)
            ).fetchone()[0]
            is None
        )


def test_a_new_version_orphans_a_rewritten_passage(lib_client, pdfs):  # noqa: F811
    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    iid = _ask(lib_client, pid, "Why 7?", anchor={"page": pg, "rects": _rects(pdf, pg, GRID)}).json()["id"]
    with pdfs["gridpool_v2"].open("rb") as f:
        assert (
            lib_client.post(
                f"/api/library/papers/{pid}/upload", files=[("files", ("v2.pdf", f, "application/pdf"))]
            ).status_code
            == 201
        )
    wait_idle(lib_client)
    assert _groups(lib_client, pid) == []  # its sentence was rewritten in v2: no mark
    it = lib_client.get(f"/api/research-items/{iid}").json()
    assert it["pin_orphaned"] and it["annotation_id"]


def test_merge_keeps_question_pins(lib_client, pdfs):  # noqa: F811
    import asyncio

    from paperpath.services import library as lib

    pid = _paper(lib_client, pdfs)
    pdf = pdfs["gridpool"]
    pg = _find_page(pdf, GRID)
    iid = _ask(lib_client, pid, "Why 7?", anchor={"page": pg, "rects": _rects(pdf, pg, GRID)}).json()["id"]
    other = upload(lib_client, pdfs["nooutline"])["imported"][0]["paper_id"]
    wait_idle(lib_client)
    rt = lib_client.app.app.state.runtime

    async def merge():
        async with rt.db.write() as c:
            lib.merge_papers(c, src=pid, dst=other)

    asyncio.run(merge())
    it = lib_client.get(f"/api/research-items/{iid}").json()
    assert it["annotation_id"]
    with rt.db.read() as c:
        assert (
            c.execute("SELECT paper_id FROM annotations WHERE id = ?", (it["annotation_id"],)).fetchone()[0]
            == other
        )


def test_hide_switch_writes_only_its_own_setting(lib_client):  # noqa: F811
    before = lib_client.get("/api/settings/reader").json()
    assert before["question_marks"] is True
    jobs0 = len(lib_client.get("/api/jobs").json())
    assert lib_client.put("/api/settings/reader/question-marks", json={"on": False}).json() == {"on": False}
    after = lib_client.get("/api/settings/reader").json()
    assert after["question_marks"] is False
    assert {k: v for k, v in after.items() if k != "question_marks"} == {
        k: v for k, v in before.items() if k != "question_marks"
    }
    assert len(lib_client.get("/api/jobs").json()) == jobs0  # no re-embed queued
