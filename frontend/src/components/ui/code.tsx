import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/** Monospace block for prompts, logs and code. `scroll` caps the height (logs). */
export function CodeBlock({ children, scroll, muted, className }: { children: ReactNode; scroll?: boolean; muted?: boolean; className?: string }) {
  return (
    <pre
      className={cn(
        "whitespace-pre-wrap rounded-lg bg-[var(--code-bg)] p-3 font-mono text-xs",
        muted ? "text-muted" : "text-[var(--code-fg)]",
        scroll && "max-h-64 overflow-auto",
        className,
      )}
    >
      {children}
    </pre>
  );
}
