/** Naming in place (docs/phases/M9b.md §9b.11): one box for renaming a file or notebook and for naming a
 * new one. Enter saves, Esc cancels, leaving the box saves (or cancels when nothing was typed); the name
 * before its suffix starts selected; the server's refusal shows under the box, which stays open. */
import { Pencil } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { cn } from "../../lib/utils";

/** Where the selection ends when the box opens: before the last suffix (`model.py` → 5), else the end. */
export function stemEnd(name: string): number {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? dot : name.length;
}

export function NameInput({
  value = "",
  label,
  verb,
  placeholder,
  note,
  onSave,
  onCancel,
  className,
}: {
  value?: string;
  label: string;
  /** "rename" or "create": the hint under the box */
  verb: "rename" | "create";
  placeholder?: string;
  /** a short extra hint, e.g. ".ipynb is added" */
  note?: string;
  /** resolves when done (the caller closes the box); rejects with the reason to show */
  onSave: (name: string) => Promise<unknown>;
  onCancel: () => void;
  className?: string;
}) {
  const [text, setText] = useState(value);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(0, stemEnd(el.value));
  }, []);
  const save = async () => {
    const name = text.trim();
    if (busy.current) return;
    if (!name || name === value) return onCancel();
    busy.current = true;
    try {
      await onSave(name);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      busy.current = false;
    }
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      void save();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onCancel();
    }
  };
  return (
    <div className={cn("flex min-w-0 flex-col gap-0.5", className)}>
      <input
        ref={ref}
        aria-label={label}
        aria-invalid={error ? true : undefined}
        value={text}
        placeholder={placeholder}
        onChange={(e) => {
          setText(e.target.value);
          setError(null);
        }}
        onKeyDown={onKey}
        onBlur={() => {
          if (!error) void save();
        }}
        className={cn("font-mono", error && "!border-bad")}
        data-testid="name-input"
      />
      {error ? (
        <span role="alert" className="text-[12px] text-bad">
          {error}
        </span>
      ) : (
        <span className="text-[11.5px] text-muted">
          Enter to {verb} · Esc to cancel{note ? ` · ${note}` : ""}
        </span>
      )}
    </div>
  );
}

/** The pencil that opens `NameInput`: shown while its row (a `group`) is pointed at or focused, always on
 * touch screens; disabled with the reason as its title. */
export function RenameButton({ label, onClick, disabled, reason, always }: { label: string; onClick: () => void; disabled?: boolean; reason?: string; always?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={disabled ? reason : "Rename"}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "inline-grid size-[26px] shrink-0 place-items-center rounded-[6px] text-muted hover:bg-surface-2 hover:text-fg focus-visible:opacity-100 disabled:cursor-not-allowed disabled:hover:bg-transparent",
        always ? "opacity-100" : "opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100",
      )}
      data-testid="rename"
    >
      <Pencil size={14} strokeWidth={1.6} aria-hidden="true" />
    </button>
  );
}
