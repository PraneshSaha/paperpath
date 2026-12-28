import type { NodeStatus, ScoreKey, Weights } from "../../lib/paths";
import { SCORE_ROWS } from "../../lib/paths";
import { cn } from "../../lib/utils";

/** One square per spine paper: done (green), needs review (amber), reading or available (accent), locked (grey). */
export function MiniSpine({ spine, label }: { spine: (NodeStatus | string)[]; label: string }) {
  return (
    <div className="mini-spine" role="img" aria-label={label}>
      {spine.map((s, i) => (
        <b key={i} className={cn(s === "done" && "done", (s === "needs_review" || s === "retake") && "review", s === "reading" && "now", s === "available" && "open")} />
      ))}
    </div>
  );
}

/** The selection score breakdown: label ×weight, a bar, the value. Weight 0 rows say why. */
export function ScoreRows({ scores, weights, noInfluence }: { scores: Partial<Record<ScoreKey, number>>; weights: Weights | null; noInfluence?: boolean }) {
  return (
    <div className="flex flex-col gap-1.5">
      {SCORE_ROWS.map(({ key, label }) => {
        const v = scores[key] ?? 0;
        const w = weights?.[key] ?? 0;
        const off = key === "influence" && noInfluence;
        return (
          <div key={key} className={cn("score-row", off && "opacity-50")} title={off ? "OpenAlex has no influential-citation counts; this weight is spread over the others" : undefined}>
            <span className="text-muted">
              {label} <span className="text-[11.5px]">×{w.toFixed(2)}</span>
            </span>
            <div className="score-bar" aria-hidden>
              <i style={{ width: `${Math.round(Math.max(0, Math.min(1, v)) * 100)}%` }} />
            </div>
            <span className="text-right text-[12px] tabular-nums">{off ? "n/a" : v.toFixed(2)}</span>
          </div>
        );
      })}
    </div>
  );
}

/** A quiz result from another path (or before a rebuild): "✓ Passed on X (78%)" or "↻ Quiz 62% on X · retest to pass". */
export function Carried({ note }: { note: string }) {
  const passed = note.startsWith("Passed");
  return (
    <div className={cn("mt-1 text-xs", passed ? "text-good" : "text-warn")} data-testid="carried">
      {passed ? "✓ " : "↻ "}
      {note}
    </div>
  );
}
