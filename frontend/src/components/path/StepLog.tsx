import type { ReactNode } from "react";
import { STEP_LABELS, STEP_ORDER, type Step } from "../../lib/paths";
import { cn } from "../../lib/utils";
import { Card, CardHeader } from "../ui/card";

/**
 * The live build log: each pipeline step with its icon (spinner / ok / error) and a mono detail line.
 * Steps not reached yet are hidden while a build runs; a failed step shows its sentence in red.
 */
export function StepLog({ steps, meta, footer, building }: { steps: Step[]; meta?: ReactNode; footer?: ReactNode; building: boolean }) {
  const by = new Map(steps.map((s) => [s.step, s]));
  const reached = STEP_ORDER.filter((id) => by.has(id) && by.get(id)!.status !== "pending");
  const shown = building && reached.length === 0 ? [STEP_ORDER[0]] : reached;
  return (
    <Card role="region" aria-label="Build log">
      <CardHeader title={<h2>Build log</h2>} actions={meta && <span className="text-xs text-muted">{meta}</span>} />
      <ol className="steps m-0 list-none p-0" aria-live="polite">
        {shown.map((id, i) => {
          const s = by.get(id);
          const status = s?.status ?? "running";
          return (
            <li key={id} className={cn("step", status)} data-step={id} data-status={status}>
              <span className="ic" aria-hidden />
              <div className="min-w-0">
                <b>
                  {i + 1}. {STEP_LABELS[id]}
                </b>
                <span className="sr-only"> — {status === "ok" ? "done" : status}</span>
                {s?.detail && status !== "running" && <div className="det">{s.detail}</div>}
              </div>
            </li>
          );
        })}
      </ol>
      {footer}
    </Card>
  );
}
