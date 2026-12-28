/** Experiments on this path (docs/phases/M15.md §15.7.3, M18 §18.1.1): counts by stored status and done per
 * week for 12 weeks. Each paper's experiments are in the paper table's Experiments column (the List view), which
 * the last line opens. Counted by the server (`experiments.per_path`). */
import type { Path } from "../../lib/paths";
import { usePathExperiments, type PathExperiments as Data } from "../../lib/speed";
import { Card, CardHeader, Label } from "../ui/card";
import { WeekBars } from "../ui/weekbars";

function compareLine(d: Data): string {
  const { done, running } = d.counts;
  if (!done)
    return `Nothing is done yet, so the weekly bars are empty.${running ? ` ${running === 1 ? "The running experiment moves" : `The ${running} running experiments move`} to done when you mark ${running === 1 ? "it" : "them"} done.` : ""}`;
  const c = d.compare;
  const untimed = d.done_untimed ? ` ${d.done_untimed} marked done before this was recorded: in the done count, in no week.` : "";
  return `This week: ${c.this_week} so far. Last 4 weeks: ${c.last4} done, the 4 weeks before: ${c.prev4}. Dropped experiments are listed but never counted as done.${untimed}`;
}

export function PathExperiments({ p, onShowList }: { p: Path; onShowList: () => void }) {
  const q = usePathExperiments(p.id);
  const d = q.data;
  if (!d) return null;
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
      <div className="text-xs">
        <button type="button" className="link no-underline hover:underline" onClick={onShowList} data-testid="xp-show-list">
          See them by paper in the List view →
        </button>
      </div>
    </Card>
  );
}
