import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

export const PILL_TONES = {
  neutral: "bg-surface-2 text-muted",
  good: "bg-good-weak text-good",
  warn: "bg-warn-weak text-warn",
  bad: "bg-bad-weak text-bad",
  acc: "bg-accent-weak text-accent",
} as const;
export type Tone = keyof typeof PILL_TONES;

/** Short status label. `wrap` lets long text break onto several lines (used for test results). */
export function Pill({ tone = "neutral", wrap, children, className, title, "data-testid": testId }: { tone?: Tone; wrap?: boolean; children: ReactNode; className?: string; title?: string; "data-testid"?: string }) {
  return (
    <span
      title={title}
      data-testid={testId}
      className={cn(
        "inline-flex items-center gap-1.5 px-2 py-0.5 text-[11.5px] leading-[18px] font-medium",
        wrap ? "rounded-lg whitespace-normal" : "rounded-full whitespace-nowrap",
        PILL_TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

/** A pill with a spinner, for "testing…", "running…". */
export function BusyPill({ children }: { children: ReactNode }) {
  return (
    <Pill>
      <span className="spin" /> {children}
    </Pill>
  );
}
