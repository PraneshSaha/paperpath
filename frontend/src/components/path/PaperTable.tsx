/** The path's one paper table (docs/phases/M18.md §18.1): the List view, with each paper's experiments and the
 * paths expanded from it. The Experiments column reads `usePathExperiments`, the same query as the card. */
import { useState } from "react";
import { NODE_STATUS_LABEL, nodeTone } from "../../lib/learn";
import { totalScore, type Path, type PathNode } from "../../lib/paths";
import { usePathExperiments, type PathExperiments } from "../../lib/speed";
import { cn } from "../../lib/utils";
import { ExperimentChip } from "../journal/ExperimentChip";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { Button } from "../ui/button";
import { Card } from "../ui/card";
import { Pill } from "../ui/pill";
import { Carried } from "./bits";
import { ExpandedChip, expandedCount } from "./Expand";
import { PassDots, PrimaryControl } from "./Primary";

type Row = PathExperiments["papers"][number];

export function PaperTable({ p, sel, onSelect }: { p: Path; sel: string | null; onSelect: (id: string) => void }) {
  const draft = p.status === "draft";
  const xp = usePathExperiments(p.id, { enabled: !draft });
  const [starting, setStarting] = useState<PathNode | null>(null);
  const rows = new Map((xp.data?.papers ?? []).map((x) => [x.node_id, x]));
  return (
    <Card className="overflow-x-auto p-0" data-testid="paper-table">
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th className="min-w-[220px]">Paper</th>
            <th>Stage</th>
            <th className="hidden sm:table-cell">Score</th>
            <th>Primary</th>
            <th>Status</th>
            {!draft && <th>Experiments</th>}
          </tr>
        </thead>
        <tbody>
          {p.nodes.map((n, i) => (
            <tr key={n.id} data-testid={`path-row-${n.paper_id}`} className={cn("cursor-pointer hover:bg-surface-2", sel === n.id && "bg-accent-weak")} onClick={() => onSelect(n.id)}>
              <td className="tabular-nums text-muted">{i + 1}</td>
              <td>
                <button type="button" className="text-left" onClick={() => onSelect(n.id)} aria-pressed={sel === n.id}>
                  <b className="font-paper">{n.title}</b> <span className="text-muted">{n.year ?? ""}</span>
                </button>{" "}
                {!n.spine && <Pill>branch</Pill>}
                {n.carried && <Carried note={n.carried} />}
              </td>
              <td className="text-[13px]">{n.stage + 1}</td>
              <td className="hidden tabular-nums sm:table-cell">{totalScore(n.scores, p.weights).toFixed(2)}</td>
              <td>
                <div className="flex flex-wrap items-center gap-2">
                  <PrimaryControl pathId={p.id} paperId={n.paper_id} state={n.primary} />
                  {n.passes && <PassDots strip={n.passes} />}
                </div>
              </td>
              <td>
                <Pill tone={nodeTone(n.status)}>{draft ? "draft" : (NODE_STATUS_LABEL[n.status] ?? n.status)}</Pill>
              </td>
              {!draft && (
                <td>
                  <ExperimentsCell n={n} row={rows.get(n.id)} pending={xp.isPending} onNew={() => setStarting(n)} />
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {!draft && (
        <StartExperimentDrawer
          open={starting !== null}
          onClose={() => setStarting(null)}
          prefill={starting ? { title: "", hypothesis: "", papers: [{ id: starting.paper_id, title: starting.title, year: starting.year }], from: p.title } : undefined}
        />
      )}
    </Card>
  );
}

/** A paper's experiment chips, "no experiment" + New experiment when it's finished with none, and "→ n paths".
 * "none yet" only when the cell would otherwise be empty; nothing while the experiments are loading. A click
 * inside never selects the row. */
export function ExperimentsCell({ n, row, pending, onNew }: { n: PathNode; row: Row | undefined; pending: boolean; onNew: () => void }) {
  const grown = expandedCount(n.expanded);
  const exps = row?.experiments ?? [];
  const lonely = Boolean(row?.finished) && !exps.length;
  const empty = !exps.length && !lonely && !grown;
  return (
    <div className="flex min-w-[140px] flex-wrap items-center gap-1" data-testid={`xp-paper-${n.paper_id}`} onClick={(e) => e.stopPropagation()}>
      {exps.map((e) => (
        <ExperimentChip key={e.id} id={e.id} title={e.title} state={e.state} note={e.state === "done" && !e.done_at ? "done (time not recorded)" : undefined} />
      ))}
      {lonely && (
        <>
          <Pill tone="warn">no experiment</Pill>
          <Button size="sm" onClick={onNew} data-testid={`xp-new-${n.paper_id}`}>
            New experiment
          </Button>
        </>
      )}
      <ExpandedChip n={grown} />
      {empty && !pending && <span className="text-xs text-muted">none yet</span>}
    </div>
  );
}
