"""Unit tests for M1 parsing: canonical text, sections, bibliography, chunks, identification helpers,
re-anchoring maps and delete safety (docs/phases/M1.md §4)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.backend.fixtures.pdfs.make_pdfs import REFERENCES, TITLE, make_all

from paperpath.ingest import bib_link, chunk, identify, sections, structure
from paperpath.ingest.pdf_text import chars_in_rects, clean, extract


@pytest.fixture(scope="module")
def pdfs(tmp_path_factory) -> dict[str, Path]:
    return make_all(tmp_path_factory.mktemp("pdfs"))


@pytest.fixture(scope="module")
def ex(pdfs):
    return {k: extract(v) for k, v in pdfs.items()}


def test_page_offsets_round_trip(ex):
    e = ex["gridpool"]
    full = e.full_text
    for i, off in enumerate(e.page_offsets):
        assert full[off : off + 20] == e.pages[i].text[:20]
        assert e.locate(off + 5) == (i, 5)


def test_rects_resolve_to_exact_words(ex):
    p = ex["gridpool"].pages[0]
    s = p.text.index("thousands of candidate")
    rects = p.span_box(s, s + len("thousands of candidate"))
    idx = chars_in_rects(p, rects)
    assert clean(p.text[idx.min() : idx.max() + 1]) == "thousands of candidate"


def test_sections_from_outline_and_heuristic(ex):
    outl = [s.title for s in sections.detect(ex["gridpool"])]
    assert outl == [
        "Abstract",
        "1 Introduction",
        "2 Related Work",
        "2.1 Region proposals",
        "3 Method",
        "4 Experiments",
        "5 Conclusion",
        "References",
    ]
    heur = sections.detect(ex["nooutline"])
    assert [(s.title, s.level) for s in heur] == [
        ("1 Introduction", 1),
        ("2 Method", 1),
        ("2.1 Details", 2),
        ("References", 1),
    ]
    # the paper title (largest font) is not a section
    assert all("Pooling Without Borders" not in s.title for s in heur)


def test_two_column_reading_order(ex):
    t = clean(ex["twocolumn"].full_text)
    assert t.index("1 Introduction") < t.index("Region-based detectors") < t.index("2 Related Work")


@pytest.mark.parametrize("name", ["gridpool", "nooutline", "authoryear"])
def test_bibliography_entries(ex, name):
    e = ex[name]
    secs = sections.detect(e)
    refs = next(s for s in secs if s.is_references)
    entries = bib_link.parse_entries(e, refs)
    assert len(entries) == len(REFERENCES)
    assert [x.title_guess for x in entries][:2] == [
        "Rich feature hierarchies for accurate object detection and semantic segmentation",
        "Fast R-CNN",
    ]
    assert entries[0].year == 2014 and entries[0].surnames[:2] == ["Girshick", "Donahue"]


def test_citation_hits_link_numeric_authoryear(ex):
    for name, source in (("gridpool", "link"), ("nooutline", "numeric"), ("authoryear", "authoryear")):
        p = structure.analyse(ex[name])
        hits = bib_link.find_hits(ex[name], p.refs, p.entries)
        assert hits and {h.source for h in hits} == {source}, name
    p = structure.analyse(ex["authoryear"])
    hits = bib_link.find_hits(ex["authoryear"], p.refs, p.entries)
    # "(Girshick et al., 2014)" → R-CNN, "(Girshick, 2015)" → Fast R-CNN (first author wins the tie with Faster R-CNN)
    assert sorted(i for h in hits for i in h.entries) == [0, 1]


@pytest.mark.parametrize(
    ("spec", "want"),
    [("12", [12]), ("2, 3", [2, 3]), ("4–6", [4, 5, 6]), ("1-3, 9", [1, 2, 3, 9]), ("3-1", [])],
)
def test_marker_expansion(spec, want):
    assert bib_link._expand(spec) == want


def _entry(i: int, title: str, year: int | None):
    return bib_link.Entry(i, str(i + 1), "", 0, [], 0, title_guess=title, year=year)


KNOWN = [(7, "Fast R-CNN", 2015), (8, "Faster R-CNN: Towards Real-Time Object Detection", 2015)]


def test_resolve_titles_fuzzy():
    long = "Faster R-CNN: Towards real-time object detection with region proposal networks"
    assert bib_link.resolve_titles([_entry(0, long, 2015)], KNOWN) == {0: (8, pytest.approx(1.0, abs=0.01))}
    # one year off (preprint vs proceedings) still resolves, at full confidence
    assert bib_link.resolve_titles([_entry(0, long, 2016)], KNOWN) == {0: (8, pytest.approx(1.0, abs=0.01))}


def test_resolve_titles_refuses_weak_or_wrong_year_matches():
    entries = [
        _entry(0, "Mask R-CNN for instance segmentation in the wild", 2017),  # shares words, different paper
        _entry(1, "Faster R-CNN: Towards real-time object detection with region proposal networks", 2019),
        _entry(2, "R-CNN", 2014),  # too short to trust a fuzzy match (under 8 normalised chars)
        _entry(3, "Faster R-CNN: Towards real-time object detection with region proposal networks", None),
    ]
    out = bib_link.resolve_titles(entries, [*KNOWN, (9, "R-CNN", 2014)])
    # same title, four years off: the year penalty takes it under the bar; without a year it resolves
    assert 0 not in out and 1 not in out and 2 not in out
    assert out == {3: (8, pytest.approx(1.0, abs=0.01))}


def test_chunks_cover_body_not_references(ex):
    e = ex["gridpool"]
    secs = sections.detect(e)
    chs = chunk.make_chunks(e, secs)
    refs = next(s for s in secs if s.is_references)
    assert chs and all(c.char_end <= refs.char_start for c in chs)
    body = clean(e.full_text[: refs.char_start])
    for phrase in ("thousands of candidate", "7 by 7 grid", "two sibling heads"):
        assert phrase in body and any(phrase in c.text for c in chs)


def test_chunk_window_and_overlap():
    import numpy as np

    from paperpath.ingest.pdf_text import Extracted, PageText

    words = " ".join(f"w{i}" for i in range(700))
    pt = PageText(
        0,
        words,
        np.zeros((len(words), 4), np.float32),
        np.zeros(len(words), np.float32),
        np.zeros(len(words), bool),
        612,
        792,
        0,
    )
    chs = chunk.make_chunks(Extracted([pt], [], []), [])
    assert len(chs) == 3
    first, second = chs[0].text.split(), chs[1].text.split()
    assert len(first) == chunk.TARGET_WORDS and first[-chunk.OVERLAP_WORDS :] == second[: chunk.OVERLAP_WORDS]


def test_identify_helpers(ex):
    assert identify.find_arxiv_id("1504.08083v2.pdf", "") == ("1504.08083", 2)
    assert identify.find_arxiv_id("paper.pdf", "see arXiv:1311.2524 [cs.CV]") == ("1311.2524", None)
    assert identify.find_arxiv_id("x.pdf", "arXiv:2016.99999v1") is None  # month 16 isn't a month
    assert identify.find_arxiv_id("cs_0102003.pdf", "") == ("cs/0102003", None)
    assert identify.find_doi("doi:10.5555/fake.2016.0042.") == "10.5555/fake.2016.0042"
    assert identify.guess_title(ex["gridpool"]) == TITLE
    assert (
        identify.guess_title(ex["nooutline"])
        == "Pooling Without Borders: A Study of Fixed-Size Region Features"
    )


def test_title_score_prefers_the_real_paper(ex):
    from paperpath.ingest.records import PaperRecord

    g = identify.guess_title(ex["gridpool"])
    right = PaperRecord(title=TITLE, authors=["Ada Lovelace"])
    wrong = PaperRecord(title="Fast R-CNN", authors=["Ross Girshick"])
    assert identify.title_score(right, ex["gridpool"], g) >= identify.CONFIRM
    assert identify.title_score(wrong, ex["gridpool"], g) < identify.ASK


def test_cleaned_map_points_back(ex):
    from paperpath.services.annotations import cleaned_with_map

    full = ex["gridpool"].full_text
    hay, pos = cleaned_with_map(full)
    i = hay.index("shares one convolutional")
    assert full[pos[i] : pos[i] + 6] == "shares"
    hy, hp = cleaned_with_map("detec-\r\ntion works")
    assert hy == "detection works" and hp[hy.index("t", 4)] > 0


def test_place_exact_then_fuzzy():
    from paperpath.services.annotations import _place

    hay = "alpha beta gamma delta. alpha beta gamma epsilon."
    s, e, score = _place("alpha beta gamma", "", " epsilon", None, hay)
    assert hay[s:e] == "alpha beta gamma" and s > 10 and score == 100  # suffix picks the 2nd occurrence
    hit = _place("alpha beta gamna delta", "", "", None, hay)
    assert hit is not None and hit[2] >= 86
    assert _place("completely different text here", "", "", None, hay) is None


def test_safe_unlink_refuses_outside_library(settings, tmp_path):
    from paperpath.services import library as lib

    mine = tmp_path / "mine.pdf"
    mine.write_bytes(b"%PDF-1.4")
    assert not lib.safe_unlink(settings, mine) and mine.exists()
    d = lib.paper_dir(settings, 5)
    assert not lib.safe_unlink(settings, d)  # a directory
    f = d / "paper.pdf"
    f.write_bytes(b"%PDF-1.4")
    link = d / "link.pdf"
    link.symlink_to(mine)
    assert not lib.safe_unlink(settings, link) and mine.exists()
    assert lib.safe_unlink(settings, f) and not f.exists()


def _blank_and_text_pdf(path: Path, pages: list[str | None], password: str | None = None) -> Path:
    from reportlab.pdfgen.canvas import Canvas

    cv = Canvas(str(path), encrypt=password)
    for text in pages:
        if text is None:
            cv.rect(100, 100, 200, 200)  # a drawing, no text layer (like a scanned page)
        else:
            cv.drawString(72, 700, text)
        cv.showPage()
    cv.save()
    return path


def test_pages_without_text_keep_offsets_aligned(tmp_path):
    p = _blank_and_text_pdf(tmp_path / "mixed.pdf", ["First page words here.", None, "Third page words."])
    e = extract(p)
    assert [pg.text.strip() for pg in e.pages] == ["First page words here.", "", "Third page words."]
    third = e.full_text.index("Third")
    assert e.locate(third) == (2, e.pages[2].text.index("Third"))
    assert e.page_offsets[2] == e.page_offsets[1] + len(e.pages[1].text) + 1
    chs = chunk.make_chunks(e, sections.detect(e))
    assert {c.page for c in chs} <= {0, 2} and any("Third" in c.text for c in chs)


def test_a_scan_with_no_text_layer_extracts_to_nothing(tmp_path):
    e = extract(_blank_and_text_pdf(tmp_path / "scan.pdf", [None, None]))
    assert len(e.pages) == 2 and sum(len(pg.text.strip()) for pg in e.pages) == 0
    assert chunk.make_chunks(e, sections.detect(e)) == []  # nothing to index, and no crash


def test_unreadable_files_get_distinct_plain_reasons(tmp_path):
    from paperpath.jobs.library_jobs import readable_parse_error

    def reason(path: Path) -> str:
        with pytest.raises(Exception) as ei:
            extract(path)
        return readable_parse_error(ei.value)

    import pypdfium2 as pdfium

    empty = tmp_path / "empty.pdf"
    doc = pdfium.PdfDocument.new()  # a valid PDF with zero pages: PDFium refuses to open it
    doc.save(str(empty))
    doc.close()
    zero_pages = reason(empty)
    locked = reason(_blank_and_text_pdf(tmp_path / "locked.pdf", ["secret words"], password="hunter2"))
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"%PDF-1.4\n" + b"\x00garbage" * 50)
    damaged = reason(junk)
    gone = reason(tmp_path / "missing.pdf")
    assert len({locked, damaged, gone}) == 3  # each real failure lands in its own category
    for msg in (zero_pages, locked, damaged, gone):
        assert "Error" not in msg and "PDFium" not in msg  # no exception names or library internals
    # anything unrecognised keeps enough detail to report
    assert "disk on fire" in readable_parse_error(RuntimeError("disk on fire"))


def test_a_zero_page_pdf_after_a_locked_one_is_not_called_password_protected(tmp_path):
    import pypdfium2 as pdfium

    from paperpath.jobs.library_jobs import readable_parse_error

    locked = _blank_and_text_pdf(tmp_path / "locked.pdf", ["secret words"], password="hunter2")
    empty = tmp_path / "empty.pdf"
    doc = pdfium.PdfDocument.new()
    doc.save(str(empty))
    doc.close()
    reasons = []
    for f in (locked, empty):
        with pytest.raises(Exception) as ei:
            extract(f)
        reasons.append(readable_parse_error(ei.value))
    assert reasons[0] != reasons[1]


def test_watcher_filters():
    from paperpath.ingest.watcher import _wanted

    root = Path("/w")
    assert _wanted(Path("/w/a.pdf"), root, True)
    assert _wanted(Path("/w/sub/a.PDF"), root, True)
    assert not _wanted(Path("/w/sub/a.pdf"), root, False)
    assert not _wanted(Path("/w/.cache/a.pdf"), root, True)
    assert not _wanted(Path("/w/a.pdf.part"), root, True)
    assert not _wanted(Path("/elsewhere/a.pdf"), root, True)


def test_grobid_tei_improves_reference_titles(ex):
    from paperpath.ingest import grobid

    tei = grobid.parse_tei(
        (Path(__file__).parents[1] / "fixtures" / "grobid" / "gridpool.tei.xml").read_text()
    )
    assert [h[0] for h in tei.headings] == ["Introduction", "Related Work", "Method"] and len(tei.refs) == 5
    p = structure.analyse(ex["gridpool"])
    assert grobid.improve_entries(p.entries, tei) == 5
    assert (
        p.entries[2].title_guess
        == "Spatial Pyramid Pooling in Deep Convolutional Networks for Visual Recognition"
    )


def _two_line_page(text: str) -> Any:
    """A page whose first line (y 100-110) runs until the hyphen mark and second (y 88-98) after it;
    each char is 10 units wide."""
    import numpy as np

    from paperpath.ingest.pdf_text import PageText

    cut = text.index("\x02") + 1
    boxes = []
    for i, _ in enumerate(text):
        x = 10 * (i if i < cut else i - cut)
        y = 100 if i < cut else 88
        boxes.append([x, y, x + 10, y + 10])
    n = len(text)
    return PageText(
        0,
        text,
        np.asarray(boxes, dtype=np.float32),
        np.full(n, 10, np.float32),
        np.zeros(n, bool),
        600,
        800,
        0,
    )


def test_a_word_hyphenated_at_a_line_end_splits_the_lines_and_joins_the_word():
    """Seen in the user's paper: pdfium marks the break in "con-cern" with \\x02 and no newline. The two
    printed lines became one, so a highlight starting mid-line covered both from the left margin, and the
    quote read "con\\x02cern"."""
    from paperpath.ingest.pdf_text import clean
    from paperpath.services.annotations import resolve_selection

    p = _two_line_page("Representation is not a con\x02cern here")
    assert [ln.text for ln in p.lines] == ["Representation is not a con\x02", "cern here"]
    start = p.text.index("not")
    r = resolve_selection(p, p.span_box(start, len(p.text)))
    assert r.quote == "not a concern here"
    first, second = r.rects
    assert first[0] == 10 * start  # starts where the selection does, not at the margin
    assert first[1] == 100 and second[1] == 88  # one box per printed line
    assert clean("a con\x02cern") == "a concern" and clean("con\x02\r\ncern") == "concern"


def test_a_selection_box_taller_than_its_line_doesnt_reach_the_next_line():
    """Seen in the user's highlights: the reader's text layer gives selection boxes taller than the printed
    line, so the box of the last selected line also covered the top of the next one, and the highlight ran
    on to it. A box counts only the line it overlaps most."""
    from paperpath.services.annotations import resolve_selection

    p = _two_line_page("first line text\x02second line text")  # lines at y 100-110 and 88-98
    tall = [0.0, 94.0, 60.0, 112.0]  # "first " (x 0-60), but reaching 4 units into the second line
    r = resolve_selection(p, [tall])
    assert r.quote == "first", r.quote
    assert all(b[1] >= 100 for b in r.rects)  # nothing on the second line
