import { ArrowLeft } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/utils";
import { Button } from "./button";
import { Card } from "./card";
import { Pill } from "./pill";

/** A highlight tag: its colour swatch and name. `on` marks the current tag in a picker. */
export function TagSwatch({ color, name, on, size = 12 }: { color: string; name?: string; on?: boolean; size?: number }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        aria-hidden
        className={cn("inline-block shrink-0 rounded-full border border-black/10", on && "ring-2 ring-accent ring-offset-1 ring-offset-surface")}
        style={{ background: color, width: size, height: size }}
      />
      {name && <span>{name}</span>}
    </span>
  );
}

/** A keyboard key, for shortcut hints. */
export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded border border-line bg-surface-2 px-1 font-mono text-[11px] text-muted">{children}</kbd>;
}

/** A job stage with a percent and a thin bar: "sections and chunks · 40%". */
export function ProgressPill({ stage, progress }: { stage: string | null; progress: number | null }) {
  const pct = Math.round((progress ?? 0) * 100);
  return (
    <Pill className="relative overflow-hidden">
      <span className="spin" />
      {stage ?? "queued"}
      {progress != null && progress > 0 && ` · ${pct}%`}
      <span aria-hidden className="absolute bottom-0 left-0 h-[2px] bg-accent" style={{ width: `${pct}%` }} />
    </Pill>
  );
}

/** First-run / nothing-here state: a sentence of what this is, and the one or two ways to start. */
export function EmptyState({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <Card dashed className="items-start gap-2 py-6">
      <h2>{title}</h2>
      <p className="max-w-prose text-muted">{children}</p>
      {actions && <div className="flex flex-wrap items-center gap-2 pt-1">{actions}</div>}
    </Card>
  );
}

/** A one-of-N filter (library status). Buttons with aria-pressed; wraps on narrow screens. */
export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
}: {
  value: T;
  onChange: (v: T) => void;
  options: readonly { value: T; label: ReactNode }[];
  label: string;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1 rounded-[var(--radius-control)] border border-line bg-surface p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            "inline-flex h-[calc(var(--h-control)-6px)] items-center gap-1.5 rounded-[5px] px-2.5 text-[12.5px] font-medium text-muted hover:text-fg",
            value === o.value && "bg-accent-weak text-accent hover:text-accent",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** A score as dots: `n` of `of` filled (a rubric criterion out of 5, a pass answer out of 4). */
export function ScoreDots({ n, of }: { n: number; of: number }) {
  return (
    <span className="dots" role="img" aria-label={`${n} of ${of}`}>
      {Array.from({ length: of }, (_, i) => (
        <i key={i} className={i < n ? "on" : undefined} />
      ))}
    </span>
  );
}

/** "← Back to …": the way back after stepping aside from a conversation (the wide view's drawer making way for
 * an answer box, "Back to the discussion"; the reader's Edit answer, "Back to Pass N review"; M14b). Sticky at
 * the top of what it sits in. */
export function BackBar({ children, onBack, className, testId }: { children: ReactNode; onBack: () => void; className?: string; testId?: string }) {
  return (
    <div className={cn("backbar", className)} data-testid={testId}>
      <Button size="sm" variant="ghost" onClick={onBack}>
        <ArrowLeft size={14} strokeWidth={1.6} /> {children}
      </Button>
    </div>
  );
}

/** Placeholder rows while a list loads: `count` rows of `lines` pulsing bars (reduced motion: still). `card`
 * gives each row the card radius (pass 4's mechanism cards); otherwise rows are control-sized (a PickList). */
export function SkeletonRows({ count = 3, lines = 1, card, className }: { count?: number; lines?: number; card?: boolean; className?: string }) {
  const widths = ["70%", "100%", "85%", "55%"];
  return (
    <>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className={cn("skel-row", card && "card", className)} aria-hidden data-testid="skeleton-row">
          {Array.from({ length: lines }, (_, j) => (
            <div key={j} className="bar" style={{ width: lines === 1 ? "60%" : widths[j % widths.length] }} />
          ))}
        </div>
      ))}
    </>
  );
}

export interface PickItem {
  key: string;
  label: ReactNode;
  /** muted, at the right: "primary", a year, "38 citing papers", a mastery % */
  meta?: ReactNode;
  testId?: string;
}

/** A column of choices, one button each: the label on the left, a muted note on the right. `picked` marks the
 * chosen one (aria-pressed). The Extend pickers (stage, concept, paper) and expand's suggested topics. */
export function PickList({ items, onPick, picked, disabled, label, testId }: { items: PickItem[]; onPick: (key: string) => void; picked?: string | null; disabled?: boolean; label: string; testId?: string }) {
  return (
    <div role="group" aria-label={label} className="flex flex-col gap-1.5" data-testid={testId}>
      {items.map((it) => (
        <button
          key={it.key}
          type="button"
          aria-pressed={picked === undefined ? undefined : picked === it.key}
          disabled={disabled}
          onClick={() => onPick(it.key)}
          data-testid={it.testId}
          className={cn(
            "flex min-h-[var(--h-control)] items-center justify-between gap-2.5 rounded-[var(--radius-control)] border border-line bg-surface px-2.5 py-2 text-left text-[13px] text-fg hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-50",
            picked === it.key && "border-accent bg-accent-weak hover:bg-accent-weak",
          )}
        >
          <span className="min-w-0">{it.label}</span>
          {it.meta != null && <small className="shrink-0 whitespace-nowrap text-[12px] tabular-nums text-muted">{it.meta}</small>}
        </button>
      ))}
    </div>
  );
}
