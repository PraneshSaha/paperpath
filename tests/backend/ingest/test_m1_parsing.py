"""Unit tests for M1 parsing: canonical text, sections, bibliography, chunks, identification helpers,
re-anchoring maps and delete safety (docs/phases/M1.md §4)."""

from __future__ import annotations

from pathlib import Path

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


def test_resolve_titles_fuzzy():
    entries = [bib_link.Entry(0, "1", "", 0, [], 0, title_guess="Fast R-CNN", year=2015)]
    known = [(7, "Fast R-CNN", 2015), (8, "Faster R-CNN: Towards Real-Time Object Detection", 2015)]
    entries[0].title_guess = "Faster R-CNN: Towards real-time object detection with region proposal networks"
    assert bib_link.resolve_titles(entries, known) == {0: (8, pytest.approx(1.0, abs=0.01))}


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


def test_readable_parse_errors():
    from paperpath.jobs.library_jobs import readable_parse_error

    assert "password" in readable_parse_error(
        Exception("Failed to load document (PDFium: Incorrect password error)")
    )
    assert "damaged" in readable_parse_error(Exception("Failed to load document (PDFium: Data format error)"))
    assert "isn't there" in readable_parse_error(FileNotFoundError("x"))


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
