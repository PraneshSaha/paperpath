import { ArrowUp, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "../ui/button";

/** Message box for a thread: Enter sends, Shift+Enter adds a line; while an answer runs it offers Stop. */
export function Composer({
  onSend,
  onStop,
  running,
  disabled,
  disabledReason,
  placeholder = "Ask a follow-up…",
  autoFocus,
}: {
  onSend: (text: string) => void;
  onStop?: () => void;
  running?: boolean;
  disabled?: boolean;
  disabledReason?: string;
  placeholder?: string;
  autoFocus?: boolean;
}) {
  const [v, setV] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, el.scrollHeight)}px`;
  }, [v]);
  const send = () => {
    const t = v.trim();
    if (!t || running || disabled) return;
    onSend(t);
    setV("");
  };
  return (
    <div className="flex items-end gap-1.5 rounded-[var(--radius-control)] border border-line bg-surface p-1.5 focus-within:border-accent">
      <textarea
        ref={ref}
        aria-label="Question"
        value={v}
        rows={1}
        autoFocus={autoFocus}
        disabled={disabled}
        title={disabled ? disabledReason : undefined}
        placeholder={disabled ? (disabledReason ?? placeholder) : placeholder}
        onChange={(e) => setV(e.target.value)}
        onKeyDown={(e) => {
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
  );
}
