import { MessageSquareQuote } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { type AnswerRef, excerpt, refLabel, type ReviewItem } from "../../lib/answerRefs";
import { cn } from "../../lib/utils";
import { type Anchor, anchorOf, Popover } from "../ui/popover";

/** What a thread does with a chip (docs/phases/M14.md §14.1.8). */
export interface AnswerRefs {
  /** the thread's numbered answers; empty → markers are stripped, no chips */
  items: ReviewItem[];
  /** the chip was clicked (or "Go to answer" tapped): show that answer */
  onOpen?: (ref: AnswerRef, anchor: Anchor) => void;
}

/**
 * "On your answer to: <question>" before a reviewer's paragraph. Hover or focus shows a short excerpt of the
 * learner's current answer (it stays while the pointer is over it; Esc closes it); a tap on a touch screen
 * opens that excerpt instead, since hover never fires there. A click shows the answer itself (`onOpen`).
 */
export function AnswerChip({ refTo, refs }: { refTo: AnswerRef; refs: AnswerRefs }) {
  const btn = useRef<HTMLButtonElement>(null);
  const [peek, setPeek] = useState<{ anchor: Anchor; tapped: boolean } | null>(null);
  const touch = useRef(false);
  const hide = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(hide.current), []);
  const label = refLabel(refTo, refs.items);
  const answers = refTo.kind === "answers" ? refTo.ns.map((n) => refs.items.find((i) => i.n === n)).filter((i): i is ReviewItem => !!i) : [];
  const show = (tapped: boolean) => {
    clearTimeout(hide.current);
    if (btn.current && (answers.length || tapped)) setPeek({ anchor: anchorOf(btn.current), tapped });
  };
  const later = () => {
    clearTimeout(hide.current);
    hide.current = setTimeout(() => setPeek((p) => (p?.tapped ? p : null)), 150);
  };
  const open = () => {
    setPeek(null);
    if (btn.current) refs.onOpen?.(refTo, anchorOf(btn.current));
  };
  return (
    <>
      <button
        ref={btn}
        type="button"
        className={cn("answer-chip", refTo.kind === "pass" && "pass")}
        aria-label={label}
        data-testid="answer-chip"
        data-ref={refTo.kind === "pass" ? "pass" : refTo.ns.join(",")}
        onPointerDown={(e) => {
          touch.current = e.pointerType === "touch";
        }}
        onMouseEnter={() => !touch.current && show(false)}
        onMouseLeave={later}
        onFocus={(e) => !touch.current && e.currentTarget.matches(":focus-visible") && show(false)}
        onBlur={later}
        onClick={() => (touch.current ? show(true) : open())}
      >
        <MessageSquareQuote size={12} strokeWidth={1.7} className="shrink-0" aria-hidden />
        <span className="min-w-0 truncate" aria-hidden>
          {refTo.kind === "pass" ? (
            <b>{label}</b>
          ) : (
            <>
              {label.slice(0, label.indexOf(":") + 1)} <b>{label.slice(label.indexOf(":") + 2)}</b>
            </>
          )}
        </span>
      </button>
      {peek && (
        <Popover anchor={peek.anchor} onClose={() => setPeek(null)} label={label} autoFocus={peek.tapped} width={300}>
          <div
            className="flex flex-col gap-1.5 text-[13px]"
            data-testid="answer-peek"
            onMouseEnter={() => clearTimeout(hide.current)}
            onMouseLeave={later}
          >
            {answers.map((a) => (
              <div key={a.n} className="flex flex-col gap-0.5">
                <span className="font-medium">{a.question}</span>
                <span className={cn("whitespace-pre-wrap", !a.answer && "text-muted")}>{a.answer ? excerpt(a.answer) : "No answer yet."}</span>
              </div>
            ))}
            {refTo.kind === "pass" && <span className="text-muted">A point about the whole pass.</span>}
            {peek.tapped && refs.onOpen && (
              <button type="button" className="self-start text-[12.5px] text-accent underline" onClick={open}>
                {refTo.kind === "pass" ? "Show the pass" : "Show my answer"}
              </button>
            )}
          </div>
        </Popover>
      )}
    </>
  );
}
