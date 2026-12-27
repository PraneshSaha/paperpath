/** Experiments on this path (docs/phases/M15.md §15.7.3): counts by stored status, done per week for 12 weeks,
 * and every paper in path order with its experiments. A finished paper with no experiment is flagged with a
 * New experiment button (the same drawer as pass 4). Counted by the server (`experiments.per_path`). */
import { useState } from "react";
import { NODE_STATUS_LABEL, nodeTone } from "../../lib/learn";
import type { Path, PathNode } from "../../lib/paths";
import { usePathExperiments, type PathExperiments as Data } from "../../lib/speed";
import { ExperimentChip } from "../journal/ExperimentChip";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { Button } from "../ui/button";
import { Card, CardHeader, Label } from "../ui/card";
import { Pill } from "../ui/pill";
import { WeekBars } from "../ui/weekbars";
import { PassDots } from "./Primary";

function compareLine(d: Data): string {
  const { done, running } = d.counts;
  if (!done)
    return `Nothing is done yet, so the weekly bars are empty.${running ? ` ${running === 1 ? "The running experiment moves" : `The ${running} running experiments move`} to done when you mark ${running === 1 ? "it" : "them"} done.` : ""}`;
  const c = d.compare;
  const untimed = d.done_untimed ? ` ${d.done_untimed} marked done before this was recorded: in the done count, in no week.` : "";
  return `This week: ${c.this_week} so far. Last 4 weeks: ${c.last4} done, the 4 weeks before: ${c.prev4}. Dropped experiments are listed but never counted as done.${untimed}`;
}

export function PathExperiments({ p }: { p: Path }) {
  const q = usePathExperiments(p.id);
  const [starting, setStarting] = useState<PathNode | null>(null);
  const d = q.data;
  if (!d) return null;
  const nodes = new Map(p.nodes.map((n) => [n.id, n]));
  const weeks = d.weeks.map((w) => w.done);
  return (
    <Card data-testid="path-experiments">
      <CardHeader title={<Label>Experiments on this path</Label>} actions={<span className="text-xs text-muted">done count by the day you marked done</span>} />
      <div className="xp-counts" data-testid="xp-counts">
        <span>
          <b data-testid="xp-done">{d.counts.done}</b> done
        </span>
        <span>
          <b data-testid="xp-running">{d.counts.running}</b> running
        </span>
        <span className="xp-minor text-muted">
          <b>{d.counts.planned}</b> planned
        </span>
        <span className="xp-minor text-muted">
          <b>{d.counts.dropped}</b> dropped
        </span>
        <span className="text-muted" data-testid="xp-papers-with">
          {d.papers_with} of {d.total_papers} papers have one
        </span>
      </div>
      <WeekBars values={weeks} label={`Experiments done per week, last 12 weeks: ${weeks.join(", ")}`} />
      <div className="sp-why">{compareLine(d)}</div>
      <div>
        <Label>By paper</Label>
        {d.papers.map((x) => {
          const n = nodes.get(x.node_id);
          if (!n) return null;
          const lonely = x.finished && !x.experiments.length;
          return (
            <div key={x.paper_id} className="xp-paper" data-testid={`xp-paper-${x.paper_id}`}>
              <span className="xp-t flex min-w-0 items-center gap-2">
                <span className="min-w-0 truncate font-paper" title={n.title}>
                  {n.title}
                </span>
                {n.passes ? <PassDots strip={n.passes} /> : <Pill tone={nodeTone(n.status)}>{NODE_STATUS_LABEL[n.status] ?? n.status}</Pill>}
              </span>
              <span className="xp-chips">
                {x.experiments.map((e) => (
                  <ExperimentChip key={e.id} id={e.id} title={e.title} state={e.state} note={e.state === "done" && !e.done_at ? "done (time not recorded)" : undefined} />
                ))}
                {lonely && (
                  <>
                    <Pill tone="warn">no experiment</Pill>
                    <Button size="sm" onClick={() => setStarting(n)} data-testid={`xp-new-${x.paper_id}`}>
                      New experiment
                    </Button>
                  </>
                )}
                {!x.experiments.length && !lonely && <span className="text-xs text-muted">none yet</span>}
              </span>
            </div>
          );
        })}
      </div>
      <StartExperimentDrawer
        open={starting !== null}
        onClose={() => setStarting(null)}
        prefill={starting ? { title: "", hypothesis: "", papers: [{ id: starting.paper_id, title: starting.title, year: starting.year }], from: p.title } : undefined}
      />
    </Card>
  );
}
