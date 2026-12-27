/** The experiment graph (docs/phases/M17.md §17.1.8–§17.1.9): one component draws every view, the experiment
 * page's family or line, Research's family sections and its focused family. An SVG laid out by `dagLayout`
 * (generations left → right), status-toned pills, a removed experiment dashed and struck through; at ≤ 640 px an
 * outline instead (each experiment under its first parent, "also from" for the others). */
import { useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import type { Lineage, LineageNode } from "../../lib/journal";
import { family, line, sub } from "../../lib/lineage";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { cn } from "../../lib/utils";
import { dagLayout, edgePath } from "../../routes/paths/graphs/layout";
import { Segmented } from "../ui/bits";
import { Card, CardHeader } from "../ui/card";
import { Pill } from "../ui/pill";
import { STATUS_TONE } from "./status";

export const NODE_W = 196;
export const NODE_H = 32;
const MAX_DRAWN = 60;

const cut = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

export interface OutlineRow {
  node: LineageNode;
  depth: number;
  /** further parents shown, besides the one it sits under */
  also: LineageNode[];
}

/** The outline's rows: each experiment under its first parent (in the set), depth-first in lineage order. */
export function outlineRows(g: Lineage): OutlineRow[] {
  const by = new Map(g.nodes.map((n) => [n.id, n]));
  const parents = new Map<string, string[]>();
  for (const [a, b] of g.edges) parents.set(b, [...(parents.get(b) ?? []), a]);
  const first = (id: string) => parents.get(id)?.[0];
  const out: OutlineRow[] = [];
  const seen = new Set<string>();
  const visit = (n: LineageNode, depth: number) => {
    if (seen.has(n.id)) return;
    seen.add(n.id);
    out.push({ node: n, depth, also: (parents.get(n.id) ?? []).slice(1).map((p) => by.get(p)!).filter(Boolean) });
    for (const k of g.nodes) if (first(k.id) === n.id) visit(k, depth + 1);
  };
  for (const n of g.nodes) if (!first(n.id)) visit(n, 0);
  for (const n of g.nodes) visit(n, 0); // never drop a node on odd data
  return out;
}

const label = (n: LineageNode, here?: string) => `${n.title}${n.id === here ? " (this experiment)" : ""}${n.deleted ? " (removed)" : ""}, ${n.status}`;

export function ExperimentGraph({ lineage, ids, here, onOpen }: { lineage: Lineage; ids?: ReadonlySet<string>; here?: string; onOpen: (id: string) => void }) {
  const narrow = useMediaQuery("(max-width: 640px)");
  const g = useMemo(() => (ids ? sub(lineage, ids) : lineage), [lineage, ids]);
  const shown = g.nodes.length > MAX_DRAWN ? sub(g, new Set(g.nodes.slice(0, MAX_DRAWN).map((n) => n.id))) : g;
  const rest = g.nodes.slice(MAX_DRAWN);
  return (
    <div className="flex flex-col gap-2" data-testid="graph-drawing">
      {narrow ? <Outline g={shown} here={here} onOpen={onOpen} /> : <Svg g={shown} here={here} onOpen={onOpen} />}
      {rest.length > 0 && (
        <p className="m-0 text-[12px] text-muted">
          and {rest.length} more: {rest.map((n) => n.title).join(", ")}
        </p>
      )}
    </div>
  );
}

function Svg({ g, here, onOpen }: { g: Lineage; here?: string; onOpen: (id: string) => void }) {
  const L = useMemo(
    () =>
      dagLayout(
        g.nodes.map((n) => n.id),
        g.edges,
        NODE_W,
        NODE_H,
      ),
    [g],
  );
  const by = new Map(g.nodes.map((n) => [n.id, n]));
  const W = L.width + 2;
  const H = L.height + 2;
  return (
    <div className="egraph">
      <svg width={W} height={H} viewBox={`-1 -1 ${W} ${H}`} role="group" aria-label="Experiment graph: parents on the left, forks to the right">
        {g.edges.map(([a, b]) => (
          <path key={`${a}-${b}`} className={cn("eedge", by.get(a)?.deleted && "del")} d={edgePath(L.pos[a], L.pos[b], NODE_W, NODE_H)} data-edge={`${a}>${b}`} />
        ))}
        {g.nodes.map((n) => {
          const p = L.pos[n.id];
          const isHere = n.id === here;
          const link = !isHere && !n.deleted;
          const open = () => link && onOpen(n.id);
          return (
            <g
              key={n.id}
              className={cn("enode", isHere && "here", n.deleted && "del")}
              transform={`translate(${p.x},${p.y})`}
              tabIndex={link ? 0 : undefined}
              role={link ? "link" : "img"}
              aria-label={label(n, here)}
              aria-current={isHere ? "page" : undefined}
              data-node={n.id}
              data-rank={L.rank[n.id]}
              onClick={open}
              onKeyDown={(e: KeyboardEvent) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), open())}
            >
              <title>
                {n.title}
                {n.deleted ? " (removed)" : ""}
              </title>
              <rect width={NODE_W} height={NODE_H} rx={8} />
              <circle className={n.status} cx={13} cy={NODE_H / 2} r={4} />
              <text x={24} y={NODE_H / 2 + 4}>
                {cut(n.title, isHere ? 19 : 25)}
              </text>
              {isHere && (
                <text className="this" x={NODE_W - 10} y={NODE_H / 2 + 4} textAnchor="end">
                  this
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function Outline({ g, here, onOpen }: { g: Lineage; here?: string; onOpen: (id: string) => void }) {
  return (
    <ul className="m-0 flex list-none flex-col p-0 text-[13px]" aria-label="Experiment graph" data-testid="graph-outline">
      {outlineRows(g).map(({ node: n, depth, also }) => (
        <li key={n.id} className="flex min-h-[30px] flex-wrap items-center gap-1.5 border-b border-line py-1 last:border-b-0" style={{ paddingLeft: depth * 18 }} data-node={n.id}>
          {depth > 0 && (
            <span className="text-muted" aria-hidden>
              ↳
            </span>
          )}
          <Pill tone={STATUS_TONE[n.status]}>{n.status}</Pill>
          {n.deleted ? (
            <>
              <s className="text-muted">{n.title}</s> <span className="text-[12px] text-muted">(removed)</span>
            </>
          ) : n.id === here ? (
            <span aria-current="page" className="flex items-center gap-1.5">
              <b>{n.title}</b>
              <Pill tone="acc">this</Pill>
            </span>
          ) : (
            <button type="button" className="text-left text-accent hover:underline" onClick={() => onOpen(n.id)}>
              {n.title}
            </button>
          )}
          {also.length > 0 && (
            <span className="basis-full text-[12px] text-muted" style={{ paddingLeft: 22 }}>
              also from {also.map((a) => a.title).join(", ")}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

export type Scope = "family" | "line";

/** The graph around one experiment: header (title, the Whole family / Its line toggle, an action), the drawing
 * and a line saying which set is shown. The experiment page and Research's focused view both use it. */
export function ExperimentGraphCard({
  lineage,
  here,
  title,
  action,
  scope,
  onScope,
  onOpen,
  id,
}: {
  lineage: Lineage;
  here: string;
  title: ReactNode;
  action?: (scope: Scope) => ReactNode;
  /** controlled scope (Research keeps it in the route); uncontrolled: page state */
  scope?: Scope;
  onScope?: (s: Scope) => void;
  onOpen: (id: string) => void;
  id?: string;
}) {
  const [own, setOwn] = useState<Scope>("family");
  const s = scope ?? own;
  const set = onScope ?? setOwn;
  const fam = useMemo(() => family(lineage, here), [lineage, here]);
  const ln = useMemo(() => line(lineage, here), [lineage, here]);
  return (
    <Card className="min-w-0" data-testid="experiment-graph">
      <CardHeader
        title={
          <h2 id={id} tabIndex={-1} className="focus:outline-none">
            {title}
          </h2>
        }
        badges={
          <Segmented
            label="What to show"
            value={s}
            onChange={set}
            options={[
              { value: "family", label: `Whole family · ${fam.size}` },
              { value: "line", label: `Its line only · ${ln.size}` },
            ]}
          />
        }
        actions={action?.(s)}
      />
      <ExperimentGraph lineage={lineage} ids={s === "line" ? ln : fam} here={here} onOpen={onOpen} />
      <span className="text-[12px] text-muted" data-testid="graph-scope-note">
        {s === "family"
          ? "Whole family: everything connected to this experiment by forks, both ways, including its siblings and their forks."
          : "Its line: what this experiment was forked from, all the way back, and every fork made from it. Siblings are left out."}
      </span>
    </Card>
  );
}
