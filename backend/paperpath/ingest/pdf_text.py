"""Canonical page text with character boxes, from pypdfium2 (docs/phases/M1.md §5.1).

Everything that stores or resolves a text position goes through here: section and chunk offsets,
annotation `text_offset`, selection-rect → text, citation hit boxes, re-anchoring. One engine means
offsets never disagree between the parser and the reader.

* Page text is built one character at a time from `FPDFText_GetUnicode`, so `text[i]` is exactly
  char `i` of the pdfium text page (pdfium's generated line breaks included). Boxes are in unrotated
  PDF user space, the same space the frontend converts selection rects into.
* The full-document text is the page texts joined by "\\n"; `page_offsets[p]` is where page p starts.
* pdfium is not thread-safe: every call holds `PDFIUM_LOCK`. Callers run this in a worker thread.
"""

from __future__ import annotations

import ctypes
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw

PDFIUM_LOCK = threading.RLock()
_BOLD_FLAG = 1 << 18  # PDF font descriptor ForceBold


@dataclass
class Line:
    start: int  # char index in the page text (inclusive)
    end: int  # exclusive, excluding the line break
    text: str
    size: float  # dominant font size
    bold: bool
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 (PDF user space, y up)


@dataclass
class PageText:
    index: int
    text: str
    boxes: np.ndarray  # (n, 4) float32: left, bottom, right, top; zeros for generated chars
    sizes: np.ndarray  # (n,) float32
    bold: np.ndarray  # (n,) bool
    width: float
    height: float
    rotation: int
    _lines: list[Line] | None = field(default=None, repr=False)

    @property
    def lines(self) -> list[Line]:
        if self._lines is None:
            self._lines = _split_lines(self)
        return self._lines

    def span_box(self, start: int, end: int) -> list[list[float]]:
        """Rects (one per visual line) covering chars [start, end)."""
        out: list[list[float]] = []
        for ln in self.lines:
            a, b = max(start, ln.start), min(end, ln.end)
            if a >= b:
                continue
            bx = self.boxes[a:b]
            bx = bx[(bx[:, 2] > bx[:, 0])]
            if len(bx):
                out.append(
                    [
                        float(bx[:, 0].min()),
                        float(bx[:, 1].min()),
                        float(bx[:, 2].max()),
                        float(bx[:, 3].max()),
                    ]
                )
        return out


@dataclass
class OutlineItem:
    level: int
    title: str
    page: int | None
    y: float | None


@dataclass
class Link:
    page: int
    rect: tuple[float, float, float, float]
    dest_page: int | None
    dest_y: float | None
    uri: str | None


@dataclass
class Extracted:
    pages: list[PageText]
    outline: list[OutlineItem]
    links: list[Link]

    @property
    def page_offsets(self) -> list[int]:
        offs, at = [], 0
        for p in self.pages:
            offs.append(at)
            at += len(p.text) + 1  # "\n" between pages
        return offs

    @property
    def full_text(self) -> str:
        return "\n".join(p.text for p in self.pages)

    def locate(self, offset: int) -> tuple[int, int]:
        """Document offset → (page index, char index in page)."""
        offs = self.page_offsets
        page = max(0, int(np.searchsorted(np.asarray(offs), offset, side="right")) - 1)
        return page, offset - offs[page]


def _page_text(doc: pdfium.PdfDocument, i: int) -> PageText:
    page = doc[i]
    tp = page.get_textpage()
    try:
        n = tp.count_chars()
        chars: list[str] = []
        boxes = np.zeros((n, 4), dtype=np.float32)
        sizes = np.zeros(n, dtype=np.float32)
        bold = np.zeros(n, dtype=bool)
        flags = ctypes.c_int(0)
        for k in range(n):
            u = raw.FPDFText_GetUnicode(tp.raw, k)
            chars.append(chr(u) if 0 < u < 0x110000 and not (0xD800 <= u <= 0xDFFF) else "�")
            if raw.FPDFText_IsGenerated(tp.raw, k) == 1:
                continue
            le, ri, bo, to = ctypes.c_double(), ctypes.c_double(), ctypes.c_double(), ctypes.c_double()
            if raw.FPDFText_GetCharBox(tp.raw, k, le, ri, bo, to):
                boxes[k] = (le.value, bo.value, ri.value, to.value)
            sizes[k] = raw.FPDFText_GetFontSize(tp.raw, k)
            weight = raw.FPDFText_GetFontWeight(tp.raw, k)
            if weight >= 600:
                bold[k] = True
            else:
                buf = ctypes.create_string_buffer(128)
                raw.FPDFText_GetFontInfo(tp.raw, k, buf, 128, ctypes.byref(flags))
                name = buf.value.decode("latin-1", "ignore").lower()
                bold[k] = "bold" in name or "black" in name or bool(flags.value & _BOLD_FLAG)
        w, h = page.get_size()
        return PageText(i, "".join(chars), boxes, sizes, bold, float(w), float(h), int(page.get_rotation()))
    finally:
        tp.close()
        page.close()


HYPHEN_BREAK = "\x02"  # pdfium's mark for a word hyphenated at a line end; no newline follows it


def _split_lines(p: PageText) -> list[Line]:
    out: list[Line] = []
    start = 0
    t = p.text
    n = len(t)
    i = 0
    while i <= n:
        if i < n and t[i] == HYPHEN_BREAK:
            i += 1  # the mark (the printed hyphen) belongs to this line; the next line starts after it
            end_here = True
        else:
            end_here = i == n or t[i] in "\r\n"
        if end_here:
            if i > start:
                seg = slice(start, i)
                bx = p.boxes[seg]
                real = bx[:, 2] > bx[:, 0]
                if real.any():
                    b = bx[real]
                    sz = p.sizes[seg][real]
                    out.append(
                        Line(
                            start,
                            i,
                            t[start:i],
                            float(np.median(sz)) if len(sz) else 0.0,
                            bool(p.bold[seg][real].mean() > 0.6),
                            (
                                float(b[:, 0].min()),
                                float(b[:, 1].min()),
                                float(b[:, 2].max()),
                                float(b[:, 3].max()),
                            ),
                        )
                    )
            # skip \r\n pairs
            while i < n and t[i] in "\r\n":
                i += 1
            start = i
            if i == n:
                break
            continue
        i += 1
    return out


def _outline(doc: pdfium.PdfDocument) -> list[OutlineItem]:
    out = []
    for it in doc.get_toc(max_depth=6):
        dest = it.get_dest()
        page = dest.get_index() if dest is not None else None
        y = None
        if dest is not None:
            try:
                _mode, pos = dest.get_view()
                if len(pos) >= 2:
                    y = float(pos[1])
            except Exception:
                y = None
        out.append(OutlineItem(int(it.level), (it.get_title() or "").strip(), page, y))
    return out


def _links(doc: pdfium.PdfDocument) -> list[Link]:
    out: list[Link] = []
    for i in range(len(doc)):
        page = doc[i]
        try:
            pos = ctypes.c_int(0)
            link = raw.FPDF_LINK()
            while raw.FPDFLink_Enumerate(page.raw, ctypes.byref(pos), ctypes.byref(link)):
                r = raw.FS_RECTF()
                if not raw.FPDFLink_GetAnnotRect(link, r):
                    continue
                dest = raw.FPDFLink_GetDest(doc.raw, link)
                if not dest:
                    action = raw.FPDFLink_GetAction(link)
                    if action and raw.FPDFAction_GetType(action) == raw.PDFACTION_GOTO:
                        dest = raw.FPDFAction_GetDest(doc.raw, action)
                dest_page = dest_y = None
                uri = None
                if dest:
                    dp = raw.FPDFDest_GetDestPageIndex(doc.raw, dest)
                    dest_page = int(dp) if dp >= 0 else None
                    has_x, has_y, has_z = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
                    x, y, z = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
                    if raw.FPDFDest_GetLocationInPage(dest, has_x, has_y, has_z, x, y, z) and has_y.value:
                        dest_y = float(y.value)
                else:
                    action = raw.FPDFLink_GetAction(link)
                    if action and raw.FPDFAction_GetType(action) == raw.PDFACTION_URI:
                        size = raw.FPDFAction_GetURIPath(doc.raw, action, None, 0)
                        buf = ctypes.create_string_buffer(size)
                        raw.FPDFAction_GetURIPath(doc.raw, action, buf, size)
                        uri = buf.value.decode("utf-8", "ignore") or None
                rect = (
                    float(min(r.left, r.right)),
                    float(min(r.bottom, r.top)),
                    float(max(r.left, r.right)),
                    float(max(r.bottom, r.top)),
                )
                out.append(Link(i, rect, dest_page, dest_y, uri))
        finally:
            page.close()
    return out


class EmptyPdfError(ValueError):
    """The file is a PDF but has no pages."""


def _open(path: Path) -> Any:
    """Open with PDFium. PDFium can report a *stale* error from an earlier file on the same thread (an empty
    PDF opened after a password-protected one says "password"), so a password error is confirmed with
    pikepdf before it's trusted."""
    try:
        return pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as e:
        if "password" not in str(e).lower():
            raise
        import pikepdf

        try:
            with pikepdf.open(str(path)) as pdf:
                n = len(pdf.pages)
        except pikepdf.PasswordError:
            raise e from None
        except Exception:
            raise pdfium.PdfiumError("Failed to load document (data format error).") from None
        if n == 0:
            raise EmptyPdfError("this PDF has no pages") from None
        raise pdfium.PdfiumError("Failed to load document (data format error).") from None


def extract(path: Path, *, with_links: bool = True) -> Extracted:
    with PDFIUM_LOCK:
        doc = _open(path)
        try:
            pages = [_page_text(doc, i) for i in range(len(doc))]
            return Extracted(pages, _outline(doc), _links(doc) if with_links else [])
        finally:
            doc.close()


def page_count(path: Path) -> int:
    with PDFIUM_LOCK:
        doc = _open(path)
        try:
            return len(doc)
        finally:
            doc.close()


# ---- per-request page cache for the reader (selection → text, citation hit boxes) ------------------
class PageCache:
    """LRU of PageText keyed by (path, mtime, page). A page is ~1 ms to rebuild; this avoids it on bursts."""

    def __init__(self, size: int = 64) -> None:
        self.size = size
        self._d: OrderedDict[tuple[str, float, int], PageText] = OrderedDict()

    def get(self, path: Path, page: int) -> PageText:
        key = (str(path), path.stat().st_mtime, page)
        with PDFIUM_LOCK:
            if key in self._d:
                self._d.move_to_end(key)
                return self._d[key]
            doc = pdfium.PdfDocument(str(path))
            try:
                if not 0 <= page < len(doc):
                    raise IndexError(f"page {page} out of range")
                pt = _page_text(doc, page)
            finally:
                doc.close()
            self._d[key] = pt
            while len(self._d) > self.size:
                self._d.popitem(last=False)
            return pt


PAGES = PageCache()


def chars_in_rects(p: PageText, rects: list[list[float]], tol: float = 1.5) -> np.ndarray:
    """Indexes of real chars whose box centre falls inside any rect (PDF user space, y up)."""
    if not len(p.boxes):
        return np.zeros(0, dtype=np.int64)
    cx = (p.boxes[:, 0] + p.boxes[:, 2]) / 2
    cy = (p.boxes[:, 1] + p.boxes[:, 3]) / 2
    real = p.boxes[:, 2] > p.boxes[:, 0]
    hit = np.zeros(len(p.boxes), dtype=bool)
    for x0, y0, x1, y1 in rects:
        lo_x, hi_x = min(x0, x1) - tol, max(x0, x1) + tol
        lo_y, hi_y = min(y0, y1) - tol, max(y0, y1) + tol
        # a selection box is one printed line, but the reader's text layer makes it taller than the line,
        # so it reaches into the next one (seen live: highlights ran on to the next line). Count only the
        # line it overlaps most, among those it overlaps sideways.
        band = _line_band(p, lo_x, hi_x, lo_y, hi_y)
        if band is not None:
            lo_y, hi_y = band
        hit |= (cx >= lo_x) & (cx <= hi_x) & (cy >= lo_y) & (cy <= hi_y)
    return np.nonzero(hit & real)[0]


def _line_band(p: PageText, lo_x: float, hi_x: float, lo_y: float, hi_y: float) -> tuple[float, float] | None:
    """The vertical extent of the printed line a box overlaps most (None if it overlaps none)."""
    best, best_overlap = None, 0.0
    for ln in p.lines:
        lx0, ly0, lx1, ly1 = ln.bbox
        if min(hi_x, lx1) <= max(lo_x, lx0):
            continue
        overlap = min(hi_y, ly1) - max(lo_y, ly0)
        if overlap > best_overlap:
            best, best_overlap = (ly0, ly1), overlap
    return best


def clean(text: str) -> str:
    """Canonical text for display and matching: line breaks become spaces, words hyphenated across a line
    break are joined (a "-" before the break, or pdfium's \\x02 mark)."""
    return cleaned_with_map(text)[0]


def cleaned_with_map(text: str) -> tuple[str, np.ndarray]:
    """`clean(text)` plus, for each cleaned char, its index in `text` (so matches map back)."""
    out: list[str] = []
    pos: list[int] = []
    n = len(text)
    i = 0
    pending_space = False
    while i < n:
        ch = text[i]
        if (
            ch == HYPHEN_BREAK
        ):  # a word hyphenated across lines: join it (the line ends here, see _split_lines)
            i += 1
            while i < n and text[i] in "\r\n":
                i += 1
            continue
        if ch == "-" and i + 1 < n and text[i + 1] in "\r\n" and out and out[-1].isalnum():
            j = i + 1
            while j < n and text[j] in "\r\n":
                j += 1
            if j < n and text[j].isalnum():  # hyphen at a line break: join the word
                i = j
                continue
        if ch.isspace():
            pending_space = bool(out)
            i += 1
            continue
        if pending_space:
            out.append(" ")
            pos.append(i)
            pending_space = False
        out.append(ch)
        pos.append(i)
        i += 1
    return "".join(out), np.asarray(pos, dtype=np.int64)
