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
  /** "Reply about this" (M14b): link the next reply to that answer (`replyKey` says which, if any can be) */
  onReply?: (key: string) => void;
}

/** The question key (or "pass") a reply about this chip links to: the first of its answers still in the pass;
 * null when none is (a removed question is never offered). */
export function replyKey(ref: AnswerRef, items: ReviewItem[]): string | null {
  if (ref.kind === "pass") return "pass";
  return ref.ns.map((n) => items.find((i) => i.n === n)).find((i) => i && !i.removed)?.key ?? null;
}

function ChipText({ refTo, label }: { refTo: AnswerRef; label: string }) {
  if (refTo.kind === "pass") return <b>{label}</b>;
  return (
    <>
      {label.slice(0, label.indexOf(":") + 1)} <b>{label.slice(label.indexOf(":") + 2)}</b>
    </>
  );
}

/**
 * "On your answer to: <question>" before a reviewer's paragraph. Hover or focus shows a short excerpt of the
 * learner's current answer (it stays while the pointer is over it; Esc closes it); a tap on a touch screen
 * opens that excerpt instead, since hover never fires there. A click shows the answer itself (`onOpen`); the
 * excerpt offers "Reply about this" (`onReply`, M14b). `variant="static"`: the same chip as words only, not a
 * button (the composer's "Replying about" and a linked reply's turn, M14b §14.6); its text is the whole
 * question (the box only ellipsises it).
 */
export function AnswerChip({ refTo, refs, variant = "button" }: { refTo: AnswerRef; refs: AnswerRefs; variant?: "button" | "static" }) {
  const btn = useRef<HTMLButtonElement>(null);
  const [peek, setPeek] = useState<{ anchor: Anchor; tapped: boolean } | null>(null);
  const touch = useRef(false);
  const hide = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(hide.current), []);
  const label = refLabel(refTo, refs.items);
  const reply = refs.onReply ? replyKey(refTo, refs.items) : null;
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
  if (variant === "static")
    return (
      <span className={cn("answer-chip static", refTo.kind === "pass" && "pass")} data-testid="answer-chip-static" data-ref={refTo.kind === "pass" ? "pass" : refTo.ns.join(",")} title={label}>
        <MessageSquareQuote size={12} strokeWidth={1.7} className="shrink-0" aria-hidden />
        <span className="min-w-0 truncate">
          <ChipText refTo={refTo} label={label} />
        </span>
      </span>
    );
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
          <ChipText refTo={refTo} label={label} />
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
            {((peek.tapped && refs.onOpen) || reply) && (
              <span className="flex flex-wrap gap-3">
                {peek.tapped && refs.onOpen && (
                  <button type="button" className="text-[12.5px] text-accent underline" onClick={open}>
                    {refTo.kind === "pass" ? "Show the pass" : "Show my answer"}
                  </button>
                )}
                {reply && (
                  <button
                    type="button"
                    className="text-[12.5px] text-accent underline"
                    data-testid="answer-reply"
                    onClick={() => {
                      setPeek(null);
                      refs.onReply?.(reply);
                    }}
                  >
                    Reply about this
                  </button>
                )}
              </span>
            )}
          </div>
        </Popover>
      )}
    </>
  );
}
