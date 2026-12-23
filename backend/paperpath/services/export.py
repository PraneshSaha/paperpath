"""Export annotations into a COPY of the PDF (PLAN §6.4, docs/phases/M1.md W6).

pikepdf writes standard annotations that other PDF readers show:
  highlight → /Highlight (QuadPoints from the stored line rects, coloured by tag, note as contents)
  note      → /Highlight plus a /Text note icon in the margin beside it
  area      → /Square around the crop, note as contents
The source file is opened read-only and never written. Output: `<home>/library/<paper_id>/<slug>.annotated.pdf`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pikepdf
from pikepdf import Array, Dictionary, Name, String

DEFAULT_COLOR = "#f5d547"


def _rgb(hex_color: str | None) -> list[float]:
    h = (hex_color or DEFAULT_COLOR).lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        h = DEFAULT_COLOR.lstrip("#")
    return [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]


def slug(title: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower()
    return s[:60].rstrip("-") or "paper"


def _pdf_date() -> str:
    return datetime.now(UTC).strftime("D:%Y%m%d%H%M%SZ")


def _contents(a: dict[str, Any], tag_names: dict[str, str]) -> str:
    parts = []
    if a.get("tag"):
        parts.append(f"[{tag_names.get(a['tag'], a['tag'])}]")
    if a.get("note_md"):
        parts.append(a["note_md"])
    return " ".join(parts)


def export_annotated(
    src: Path,
    dest: Path,
    annotations: list[dict[str, Any]],
    *,
    tag_colors: dict[str, str],
    tag_names: dict[str, str],
) -> int:
    """Write `dest`; returns the number of annotations written. Orphans are skipped."""
    written = 0
    with pikepdf.open(src) as pdf:
        for a in annotations:
            if a.get("is_orphaned") or a.get("page") is None or not a.get("rects"):
                continue
            if not 0 <= a["page"] < len(pdf.pages):
                continue
            page = pdf.pages[a["page"]]
            color = Array(_rgb(a.get("color") or tag_colors.get(a.get("tag") or "", DEFAULT_COLOR)))
            rects = a["rects"]
            x0 = min(r[0] for r in rects)
            y0 = min(r[1] for r in rects)
            x1 = max(r[2] for r in rects)
            y1 = max(r[3] for r in rects)
            contents = _contents(a, tag_names)
            common = {
                "/Type": Name.Annot,
                "/Rect": Array([x0, y0, x1, y1]),
                "/C": color,
                "/T": String("PaperPath"),
                "/M": String(_pdf_date()),
                "/NM": String(a["id"]),
                "/F": 4,  # print
            }
            if contents:
                common["/Contents"] = String(contents)
            annots = []
            if a["kind"] == "area":
                annots.append(Dictionary({**common, "/Subtype": Name.Square, "/BS": Dictionary({"/W": 1.5})}))
            else:
                quads: list[float] = []
                for r in rects:  # QuadPoints: x1 y1 (top-left) x2 y2 (top-right) x3 y3 (bottom-left) x4 y4
                    quads += [r[0], r[3], r[2], r[3], r[0], r[1], r[2], r[1]]
                annots.append(
                    Dictionary(
                        {**common, "/Subtype": Name.Highlight, "/QuadPoints": Array(quads), "/CA": 0.45}
                    )
                )
                if a["kind"] == "note" and a.get("note_md"):
                    w = float(page.mediabox[2])
                    nx = min(w - 22, x1 + 6)
                    annots.append(
                        Dictionary(
                            {
                                **common,
                                "/Subtype": Name.Text,
                                "/Rect": Array([nx, y1 - 18, nx + 18, y1]),
                                "/Name": Name.Comment,
                                "/Open": False,
                            }
                        )
                    )
            if "/Annots" not in page.obj:
                page.obj["/Annots"] = Array()
            for d in annots:
                page.obj["/Annots"].append(pdf.make_indirect(d))
            written += 1
        tmp = dest.with_name(dest.name + ".part")
        pdf.save(tmp)
    tmp.replace(dest)
    return written


def read_back(path: Path) -> list[dict[str, Any]]:
    """For tests and the scenario run: the PaperPath annotations in an exported file."""
    out = []
    with pikepdf.open(path) as pdf:
        for i, page in enumerate(pdf.pages):
            for an in page.obj.get("/Annots") or []:
                if str(an.get("/T", "")) != "PaperPath":
                    continue
                out.append(
                    {
                        "page": i,
                        "subtype": str(an.get("/Subtype")),
                        "id": str(an.get("/NM", "")),
                        "rect": [float(v) for v in (an.get("/Rect") or [])],
                        "contents": str(an.get("/Contents", "")),
                    }
                )
    return out


def notes_markdown(c: Any, paper_id: int, tag_names: dict[str, str] | None = None) -> str:
    """The paper's notes and five passes as Markdown (M7 §7.5): pass 2 once per path the paper is primary on,
    with that path's dimensions; then highlights and notes in page order."""
    from paperpath.services import annotations as ann
    from paperpath.services import passes

    r = c.execute("SELECT title, year FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if r is None:
        raise LookupError(paper_id)
    title, year = r[0] or "Untitled", r[1]
    answers = passes.answers(c, paper_id)
    done = set(passes.done_passes(c, paper_id))
    paths = passes.primary_paths(c, paper_id)
    out = [f"# {title}" + (f" ({year})" if year else ""), ""]
    if paths:
        out += ["Primary paper on: " + ", ".join(p["title"] or p["id"] for p in paths), ""]

    def qa(items: list[tuple[str, str]]) -> None:
        for question, key in items:
            out.append(f"**{question}**")
            out.append("")
            out.append(answers.get(key, "").strip() or "_Not answered yet._")
            out.append("")

    if answers or done:
        out += ["## Five passes", ""]
        for i, spec in enumerate(passes.template(), start=1):
            out += [f"### Pass {i}: {spec['title']}" + (" ✓" if i in done else ""), ""]
            if spec.get("dimensions"):
                if not paths:
                    out += ["_Pass 2's dimensions belong to a path; this paper isn't primary on one._", ""]
                for p in paths:
                    dims = passes.dimensions(c, p["id"])["dimensions"]
                    if len(paths) > 1:
                        out += [f"#### Dimensions of {p['title']}", ""]
                    qa([(f"{d['name']}: {d['question']}", passes.dim_key(d["id"])) for d in dims])
            else:
                qa([(q["text"], f"{spec['key']}.{q['key']}") for q in spec["questions"]])
    notes = [
        a
        for a in ann.list_for_paper(c, paper_id)
        if not ann.is_pin(a["kind"]) and (a["quote"] or a["note_md"])
    ]
    if notes:
        out += ["## Highlights and notes", ""]
        for a in notes:
            tag = (tag_names or {}).get(a["tag"] or "", "")
            head = (
                f"- p. {a['page'] + 1}"
                + (f" · {tag}" if tag else "")
                + ("" if not a["is_orphaned"] else " · (not found in the current PDF)")
            )
            out.append(head + (f": “{a['quote'].strip()}”" if a["quote"] else ""))
            if a["note_md"]:
                out += ["", "  " + a["note_md"].strip().replace("\n", "\n  "), ""]
    return "\n".join(out).rstrip() + "\n"
