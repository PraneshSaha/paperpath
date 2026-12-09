"""Optional GROBID (PLAN §4.3, docs/phases/M1.md W4, Q4: built now, off by default).

When enabled in Preferences → Library, the parse job sends the PDF to your GROBID server
(`docker run -p 8070:8070 grobid/grobid`) and uses its TEI for two things only:
  * section headings: placed into the canonical text by matching the heading text;
  * reference titles, years and authors: better than our regex guesses.
The canonical text (offsets, highlights) always stays pypdfium2's. If GROBID is down or slow, parsing
goes on without it.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from paperpath.ingest.bib_link import Entry

TEI = {"t": "http://www.tei-c.org/ns/1.0"}


@dataclass
class TeiRef:
    title: str
    year: int | None
    surnames: list[str] = field(default_factory=list)


@dataclass
class Tei:
    headings: list[tuple[str, str | None]]  # (title, number like "2.1" or None)
    refs: list[TeiRef]


def parse_tei(xml: str) -> Tei:
    root = ET.fromstring(xml)
    heads: list[tuple[str, str | None]] = []
    for div in root.iterfind(".//t:text/t:body/t:div", TEI):
        h = div.find("t:head", TEI)
        text = (h.text or "").strip() if h is not None else ""
        if h is not None and text:
            heads.append((" ".join(text.split()), h.get("n")))
    refs: list[TeiRef] = []
    for b in root.iterfind(".//t:listBibl/t:biblStruct", TEI):
        t = b.find("t:analytic/t:title", TEI)
        if t is None or not (t.text or "").strip():
            t = b.find("t:monogr/t:title", TEI)
        title = " ".join((t.text or "").split()) if t is not None else ""
        d = b.find(".//t:imprint/t:date", TEI)
        when = (d.get("when") if d is not None else None) or ""
        year = int(when[:4]) if re.match(r"^\d{4}", when) else None
        names = [
            " ".join((s.text or "").split()) for s in b.iterfind(".//t:author/t:persName/t:surname", TEI)
        ]
        refs.append(TeiRef(title, year, [n for n in names if n]))
    return Tei(heads, refs)


async def process(url: str, pdf: Path, timeout: float = 120) -> Tei:
    async with httpx.AsyncClient(timeout=timeout) as c:
        with pdf.open("rb") as f:
            r = await c.post(
                f"{url.rstrip('/')}/api/processFulltextDocument",
                files={"input": (pdf.name, f, "application/pdf")},
                data={"consolidateHeader": "0", "consolidateCitations": "0"},
            )
        r.raise_for_status()
        return parse_tei(r.text)


def improve_entries(entries: list[Entry], tei: Tei) -> int:
    """Replace regex title/year/author guesses with GROBID's, matched by order when the counts agree,
    else by year + first surname. Returns how many entries were improved."""
    if not tei.refs:
        return 0
    n = 0
    if len(tei.refs) == len(entries):
        pairs = list(zip(entries, tei.refs, strict=True))
    else:
        pairs = []
        for e in entries:
            for r in tei.refs:
                if r.year == e.year and r.surnames[:1] and r.surnames[0] in e.raw:
                    pairs.append((e, r))
                    break
    for e, r in pairs:
        if r.title:
            e.title_guess = r.title
            e.year = r.year or e.year
            e.surnames = r.surnames or e.surnames
            n += 1
    return n
