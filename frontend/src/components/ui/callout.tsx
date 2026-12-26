import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

const tones = {
  info: "border-line bg-surface-2",
  good: "border-good bg-good-weak",
  warn: "border-warn bg-warn-weak",
  bad: "border-bad bg-bad-weak",
} as const;

/** Inline notice: warnings (keyless S2, subscription terms), empty states, something done (good), errors that need a sentence. */
export function Callout({ tone = "info", title, children, className, "data-testid": testId }: { tone?: keyof typeof tones; title?: ReactNode; children: ReactNode; className?: string; "data-testid"?: string }) {
  return (
    <div role={tone === "info" ? undefined : "note"} data-testid={testId} className={cn("flex flex-col gap-1 rounded-[var(--radius-card)] border px-4 py-3 text-[13px]", tones[tone], className)}>
      {title && <b className="text-[14px]">{title}</b>}
      <div className="text-fg/90">{children}</div>
    </div>
  );
}
