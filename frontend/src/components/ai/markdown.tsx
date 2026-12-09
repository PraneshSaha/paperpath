import { lazy, Suspense } from "react";
import { cn } from "../../lib/utils";

// react-markdown + KaTeX are ~135 KB gzipped: load them on the first answer, not with every paper.
const Impl = lazy(() => import("./markdown-impl"));

/** Start loading the renderer early (e.g. when Ask becomes available), so the first answer has no delay. */
export function preloadMarkdown(): void {
  void import("./markdown-impl");
}

/**
 * Model-written Markdown with math ($…$, $$…$$). Raw HTML is never rendered, and links open in a new tab
 * without access to this page. Plain text shows while the renderer loads.
 */
export function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <Suspense fallback={<div className={cn("md whitespace-pre-wrap", className)}>{children}</div>}>
      <Impl className={className}>{children}</Impl>
    </Suspense>
  );
}

/** An answer as it streams: Markdown so far plus a caret; screen readers hear it once it's complete. */
export function StreamingText({ text, streaming, className }: { text: string; streaming: boolean; className?: string }) {
  return (
    <div className={cn("relative", className)} aria-busy={streaming} aria-live={streaming ? "off" : "polite"}>
      {text ? <Markdown>{text}</Markdown> : streaming ? <span className="text-[13px] text-muted">Thinking…</span> : null}
      {streaming && text && <span className="stream-caret" aria-hidden />}
    </div>
  );
}
