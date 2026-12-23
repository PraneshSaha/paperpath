import { Check, MessageSquare, MessagesSquare } from "lucide-react";
import { useRef, useState, type PointerEvent } from "react";
import type { Annotation, CitationHit, HighlightTag } from "../../lib/library";
import type { QuestionGroup } from "../../lib/passes";
import { layoutMargin, toCssBox, type Box, type MarginItem } from "./geometry";
import type { PageInfo } from "./usePdfViewer";

export function tagColor(a: Pick<Annotation, "tag" | "color">, tags: readonly HighlightTag[]): string {
  return tags.find((t) => t.id === a.tag)?.color ?? a.color ?? "#f5d547";
}

const px = (b: Box) => ({ left: b.left, top: b.top, width: b.right - b.left, height: b.bottom - b.top });

/** Highlights and area boxes for one page. Painted under the text layer; never takes pointer events.
 * Question marks (M13) come last, so their dotted line sits on top of a highlight under them. */
export function BelowLayer({ info, anns, tags, flash, qgroups = [] }: { info: PageInfo; anns: Annotation[]; tags: HighlightTag[]; flash: string | null; qgroups?: QuestionGroup[] }) {
  return (
    <>
      {anns.map((a) =>
        a.rects.map((r, i) => {
          const b = toCssBox(info.vp, r);
          if (a.kind === "thread") {
            // a passage you asked about: a light wash and underline, so it reads differently from your highlights
            return <div key={`${a.id}-${i}`} data-ann={a.id} className="pp-asked" style={{ ...px(b), outline: flash === a.id ? "2px solid var(--accent)" : undefined }} />;
          }
          const c = tagColor(a, tags);
          return (
            <div
              key={`${a.id}-${i}`}
              data-ann={a.id}
              className={a.kind === "area" ? "pp-area" : "pp-hl"}
              style={{ ...px(b), ["--hl" as string]: c, outline: flash === a.id ? `2px solid ${c}` : undefined }}
            />
          );
        }),
      )}
      {qgroups.map((g) =>
        g.rects.map((r, i) => <div key={`${g.group_id}-${i}`} data-qmark={g.group_id} className="pp-q" style={px(toCssBox(info.vp, r))} />),
      )}
    </>
  );
}

/** Citation hit boxes, margin note icons and the area tool's drag surface, above the text layer. */
export function AboveLayer({
  info,
  anns,
  hits,
  tags,
  areaMode,
  onCiteEnter,
  onCiteLeave,
  onCiteClick,
  onNoteClick,
  onThreadClick,
  onArea,
  threadTitles,
  qgroups = [],
  onQuestionClick,
  qflash,
}: {
  info: PageInfo;
  anns: Annotation[];
  hits: CitationHit[];
  tags: HighlightTag[];
  areaMode: boolean;
  onCiteEnter: (h: CitationHit, el: HTMLElement, viaKeyboard: boolean) => void;
  onCiteLeave: () => void;
  onCiteClick: (h: CitationHit) => void;
  onNoteClick: (a: Annotation, el: HTMLElement) => void;
  onThreadClick: (a: Annotation) => void;
  onArea: (page: PageInfo, box: Box) => void;
  /** annotation id → its thread's title (for the link's label and tooltip) */
  threadTitles?: ReadonlyMap<string, string>;
  /** M13: this page's question marks (empty when they're hidden) */
  qgroups?: QuestionGroup[];
  onQuestionClick?: (g: QuestionGroup, el: HTMLElement) => void;
  /** M13: "Show on page" — a short-lived box over a passage, painted even when marks are hidden */
  qflash?: { rects: number[][]; n: number } | null;
}) {
  // the margin's note icons, question chips and thread chips, side by side on their lines (M13 §13.1 6)
  const narrow = info.vp.width < 520;
  const notes = anns.filter((a) => a.note_md?.trim());
  const threads = anns.filter((a) => a.kind === "thread");
  const items: MarginItem[] = [
    ...notes.map((a) => ({ key: `n:${a.id}`, column: "note" as const, top: toCssBox(info.vp, a.rects[0]).top - 2 })),
    ...qgroups.map((g) => ({ key: `q:${g.group_id}`, column: "question" as const, top: toCssBox(info.vp, g.rects[0]).top - 1 })),
    ...threads.map((a) => ({ key: `t:${a.id}`, column: "thread" as const, top: toCssBox(info.vp, a.rects[a.rects.length - 1]).top - 2 })),
  ];
  const at = layoutMargin(items, { narrow });
  return (
    <>
      {!areaMode &&
        hits.map((h, i) => {
          const b = toCssBox(info.vp, h.rect);
          return (
            <button
              key={i}
              type="button"
              className="pp-cite"
              aria-label={h.entries.length > 1 ? `Citation (${h.entries.length} references)` : "Citation"}
              style={px({ ...b, top: b.top - 1, bottom: b.bottom + 1 })}
              onMouseEnter={(e) => onCiteEnter(h, e.currentTarget, false)}
              onMouseLeave={onCiteLeave}
              // a mouse click also focuses the button; only keyboard focus (focus-visible) opens the card
              onFocus={(e) => e.currentTarget.matches(":focus-visible") && onCiteEnter(h, e.currentTarget, true)}
              onClick={() => onCiteClick(h)}
            />
          );
        })}
      {notes.map((a) => {
          const p = at.get(`n:${a.id}`)!;
          return (
            <button
              key={a.id}
              type="button"
              className="pp-margin"
              aria-label="Open note"
              title={a.note_md ?? ""}
              style={{ top: p.top, right: p.right, color: tagColor(a, tags) }}
              onClick={(e) => onNoteClick(a, e.currentTarget)}
            >
              <MessageSquare size={14} strokeWidth={2} />
            </button>
          );
        })}
      {qgroups.map((g) => {
        // the passage's questions: a count, or a tick once every one is answered (M13 §13.1 6–7)
        const p = at.get(`q:${g.group_id}`)!;
        const n = g.items.length;
        const label = `${n} question${n === 1 ? "" : "s"} on this passage${g.answered ? ", answered" : ""}`;
        return (
          <button
            key={g.group_id}
            type="button"
            className="pp-qchip"
            data-answered={g.answered || undefined}
            data-group={g.group_id}
            aria-label={label}
            title={g.items[0].text.slice(0, 120) + (n > 1 ? `  +${n - 1} more` : "")}
            style={{ top: p.top, right: p.right }}
            onClick={(e) => onQuestionClick?.(g, e.currentTarget)}
          >
            {g.answered ? <Check size={11} strokeWidth={2.6} aria-hidden /> : <span aria-hidden>?</span>}
            {n}
          </button>
        );
      })}
      {qflash && qflash.rects.map((r, i) => <div key={`${qflash.n}-${i}`} className="pp-qflash" style={px(toCssBox(info.vp, r))} />)}
      {threads.map((a) => {
          // a small link beside the end of the passage, back to the explanation or conversation about it
          const p = at.get(`t:${a.id}`)!;
          const title = threadTitles?.get(a.id) ?? (a.quote ? `“${a.quote.slice(0, 80)}”` : "Thread");
          const label = title.startsWith("Explain") ? "explained" : "asked";
          return (
            <button
              key={a.id}
              type="button"
              className="pp-thread"
              aria-label="Open thread"
              title={`${title} (open the ${label === "explained" ? "explanation" : "conversation"})`}
              style={{ top: p.top, right: p.right }} // in the margin, level with the passage's last line: never over the text
              onClick={() => onThreadClick(a)}
            >
              <MessagesSquare size={11} strokeWidth={2.2} />
              {label}
            </button>
          );
        })}
      {areaMode && <AreaSurface info={info} onArea={onArea} />}
    </>
  );
}

function AreaSurface({ info, onArea }: { info: PageInfo; onArea: (page: PageInfo, box: Box) => void }) {
  const start = useRef<{ x: number; y: number } | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  const at = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    return { x: Math.max(0, Math.min(r.width, e.clientX - r.left)), y: Math.max(0, Math.min(r.height, e.clientY - r.top)) };
  };
  const boxFrom = (a: { x: number; y: number }, b: { x: number; y: number }): Box => ({
    left: Math.min(a.x, b.x),
    top: Math.min(a.y, b.y),
    right: Math.max(a.x, b.x),
    bottom: Math.max(a.y, b.y),
  });
  return (
    <div
      className="pp-area-surface"
      aria-label="Drag to select an area"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        start.current = at(e);
        setBox(null);
      }}
      onPointerMove={(e) => start.current && setBox(boxFrom(start.current, at(e)))}
      onPointerUp={(e) => {
        if (!start.current) return;
        const b = boxFrom(start.current, at(e));
        start.current = null;
        setBox(null);
        if (b.right - b.left > 8 && b.bottom - b.top > 8) onArea(info, b);
      }}
    >
      {box && <div className="pp-area-draft" style={px(box)} />}
    </div>
  );
}
