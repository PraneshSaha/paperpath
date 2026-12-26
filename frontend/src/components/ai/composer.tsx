import { ArrowUp, Square } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { cn } from "../../lib/utils";
import { Button } from "../ui/button";

/** Something the learner can @mention (a discussion's agents, M10). `outside`: not a member yet. */
export interface MentionOption {
  handle: string;
  label: ReactNode;
  hint?: string;
  outside?: boolean;
}

/** The @word being typed just before the caret, if any. */
export function mentionQuery(text: string, caret: number): string | null {
  const m = /(?:^|[\s(])@([A-Za-z0-9]*)$/.exec(text.slice(0, caret));
  return m ? m[1].toLowerCase() : null;
}

/** Message box for a thread: Enter sends, Shift+Enter adds a line; while an answer runs it offers Stop.
 * With `mentions`, typing @ opens a menu (arrow keys, Enter or Tab picks, Esc closes). `footer` sits under
 * the box (a discussion's rounds and recipients), `header` above it (a pass review's "Replying about"; the box
 * is described by it); `onDraft` sees the text as it's typed. `prefill` adds text from outside ("I disagree"):
 * appended on a new line to what's there, never replacing it, then the box takes focus with the caret at the
 * end; a new `nonce` adds it again. */
export function Composer({
  onSend,
  onStop,
  running,
  disabled,
  disabledReason,
  placeholder = "Ask a follow-up…",
  autoFocus,
  mentions,
  footer,
  header,
  prefill,
  onDraft,
  initial = "",
  label = "Question",
}: {
  onSend: (text: string) => void;
  onStop?: () => void;
  running?: boolean;
  disabled?: boolean;
  disabledReason?: string;
  placeholder?: string;
  autoFocus?: boolean;
  mentions?: MentionOption[];
  footer?: ReactNode;
  header?: ReactNode;
  prefill?: { text: string; nonce: number };
  onDraft?: (text: string) => void;
  /** Text to start with (a draft kept across a remount). */
  initial?: string;
  label?: string;
}) {
  const [v, setV] = useState(initial);
  const [caret, setCaret] = useState(0);
  const [idx, setIdx] = useState(0);
  const [closed, setClosed] = useState(false);
  const ref = useRef<HTMLTextAreaElement>(null);
  const headerId = useId();
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, el.scrollHeight)}px`;
  }, [v]);
  const valueRef = useRef(v);
  valueRef.current = v;
  useEffect(() => {
    if (!prefill) return;
    const cur = valueRef.current;
    const t = prefill.text ? (cur ? `${cur.replace(/\s+$/, "")}\n${prefill.text}` : prefill.text) : cur;
    if (t !== cur) set(t, t.length);
    requestAnimationFrame(() => {
      ref.current?.focus();
      ref.current?.setSelectionRange(t.length, t.length);
    });
  }, [prefill?.nonce]);
  const set = (t: string, c: number) => {
    setV(t);
    setCaret(c);
    setClosed(false);
    onDraft?.(t);
  };
  const q = mentions ? mentionQuery(v, caret) : null;
  const opts = q === null || closed ? [] : (mentions ?? []).filter((m) => m.handle.startsWith(q));
  const sel = Math.min(idx, Math.max(0, opts.length - 1));
  const pick = (h: string) => {
    const before = v.slice(0, caret).replace(/@[A-Za-z0-9]*$/, `@${h} `);
    const t = before + v.slice(caret);
    set(t, before.length);
    setIdx(0);
    requestAnimationFrame(() => {
      ref.current?.focus();
      ref.current?.setSelectionRange(before.length, before.length);
    });
  };
  const send = () => {
    const t = v.trim();
    if (!t || running || disabled) return;
    onSend(t);
    set("", 0);
  };
  return (
    <div className="relative flex flex-col gap-1.5">
      {opts.length > 0 && (
        <div role="listbox" aria-label="Mention" className="absolute bottom-[calc(100%+4px)] left-1 z-20 flex w-[280px] flex-col rounded-[var(--radius-card)] border border-line bg-surface p-1 shadow-[var(--shadow)]">
          {opts.map((o, i) => (
            <button
              key={o.handle}
              type="button"
              role="option"
              aria-selected={i === sel}
              data-handle={o.handle}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(o.handle);
              }}
              className={cn("flex flex-col gap-px rounded-md px-2.5 py-1.5 text-left text-[13px] hover:bg-surface-2", i === sel && "bg-accent-weak")}
            >
              <span>
                @{o.handle} {o.outside && <small className="text-muted">· not in this discussion</small>}
              </span>
              {o.hint && <small className="truncate text-[12px] text-muted">{o.hint}</small>}
            </button>
          ))}
        </div>
      )}
      {header && (
        <div id={headerId} className="composer-header">
          {header}
        </div>
      )}
      <div className="flex items-end gap-1.5 rounded-[var(--radius-control)] border border-line bg-surface p-1.5 focus-within:border-accent">
        <textarea
          ref={ref}
          aria-label={label}
          aria-describedby={header ? headerId : undefined}
          value={v}
          rows={1}
          autoFocus={autoFocus}
          disabled={disabled}
          title={disabled ? disabledReason : undefined}
          placeholder={disabled ? (disabledReason ?? placeholder) : placeholder}
          onChange={(e) => set(e.target.value, e.target.selectionStart)}
          onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
          onKeyDown={(e) => {
            if (opts.length) {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                setIdx((sel + (e.key === "ArrowDown" ? 1 : opts.length - 1)) % opts.length);
                return;
              }
              if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") {
                e.preventDefault();
                pick(opts[sel].handle);
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                setClosed(true);
                return;
              }
            }
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          className="min-h-[28px] flex-1 resize-none !border-0 !bg-transparent !p-1 text-[13.5px] !shadow-none !outline-none"
        />
        {running ? (
          <Button size="sm" variant="default" onClick={onStop} aria-label="Stop">
            <Square size={12} strokeWidth={2.4} /> Stop
          </Button>
        ) : (
          <Button size="sm" variant="primary" onClick={send} disabled={disabled || !v.trim()} aria-label="Send">
            <ArrowUp size={14} strokeWidth={2} />
          </Button>
        )}
      </div>
      {footer}
    </div>
  );
}
