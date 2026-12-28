import { useMemo, type KeyboardEvent } from "react";
import { fmtK, type Path, type PathNode } from "../../../lib/paths";
import { cn } from "../../../lib/utils";
import { ExpandBadge, expandedCount, expandedLabel } from "../../../components/path/Expand";

/** ", expanded into 2 paths" for a node's label (empty when none). */
function grownLabel(n: PathNode): string {
  const k = expandedCount(n.expanded);
  return k ? `, expanded into ${expandedLabel(k).slice(2)}` : "";
}
import { citationLayout, conceptLayout, edgePath, NODE_H, NODE_W, shortTitle, spineLayout } from "./layout";

function keyActivate(fn: () => void) {
  return (e: KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fn();
    }
  };
}

function nodeClass(n: PathNode, draft: boolean, sel: boolean) {
  return cn("gnode", n.spine && "spine", n.status, draft && "draft", sel && "sel");
}

/** Path view: stage bands, the spine (solid) and branches (dashed). */
export function SpineGraph({ path, sel, onSelect }: { path: Path; sel: string | null; onSelect: (id: string) => void }) {
  const L = useMemo(() => spineLayout(path), [path]);
  const draft = path.status === "draft";
  return (
    <svg width={L.width} height={L.height} viewBox={`0 0 ${L.width} ${L.height}`} role="group" aria-label="Learning path graph">
      {L.bands.map((b) => (
        <g key={b.stage}>
          <rect className="stage-band" x={b.x} y={22} width={b.width} height={L.height - 46} rx={8} />
          <text className="stage-lbl" x={b.x + 8} y={15}>
            {b.stage + 1} · {b.title.length > Math.floor(b.width / 7) ? b.title.slice(0, Math.max(4, Math.floor(b.width / 7) - 1)) + "…" : b.title}
          </text>
        </g>
      ))}
      {L.edges.map((e) => (
        <path key={`${e.src}-${e.dst}`} className={cn("gedge", e.spine && "spine")} d={edgePath(L.pos[e.src], L.pos[e.dst])} strokeDasharray={e.spine ? undefined : "4 3"} />
      ))}
      {path.nodes.map((n) => {
        const q = L.pos[n.id];
        return (
          <g
            key={n.id}
            className={nodeClass(n, draft, sel === n.id)}
            tabIndex={0}
            role="button"
            aria-label={`${n.title} (${n.year ?? "?"}), stage ${n.stage + 1}${n.spine ? ", spine" : ", branch"}${grownLabel(n)}`}
            aria-pressed={sel === n.id}
            data-node={n.id}
            onClick={() => onSelect(n.id)}
            onKeyDown={keyActivate(() => onSelect(n.id))}
          >
            <title>{n.title}</title>
            <rect x={q.x} y={q.y} width={NODE_W} height={NODE_H} rx={7} />
            <text x={q.x + 10} y={q.y + 19} fontWeight={600}>
              {shortTitle(n.title)}
            </text>
            <text className="yr" x={q.x + 10} y={q.y + 35}>
              {n.year ?? "?"} · {fmtK(n.citations)} cites{n.impl && n.impl !== "theory" ? " · code" : ""}
              {n.kind === "frontier" ? " · new" : ""}
            </text>
            {n.status === "available" && <circle className="dot" cx={q.x + NODE_W - 12} cy={q.y + 12} r={5} fill="var(--accent)" />}
            <ExpandBadge x={q.x + NODE_W} y={q.y} n={expandedCount(n.expanded)} />
          </g>
        );
      })}
      <g fontFamily="var(--f-ui)" fontSize={11} fill="var(--muted)">
        <line x1={20} y1={L.height - 9} x2={44} y2={L.height - 9} stroke="var(--fg)" strokeWidth={2} />
        <text x={50} y={L.height - 5}>
          spine
        </text>
        <line x1={96} y1={L.height - 9} x2={120} y2={L.height - 9} stroke="var(--muted)" strokeDasharray="4 3" />
        <text x={126} y={L.height - 5}>
          side branch
        </text>
        <text x={212} y={L.height - 5}>
          code = implementable
        </text>
      </g>
    </svg>
  );
}

/** Citation graph: year axis, node size = log citations, edges = citations within the path. */
export function CitationGraph({ path, sel, onSelect }: { path: Path; sel: string | null; onSelect: (id: string) => void }) {
  const L = useMemo(() => citationLayout(path.nodes), [path.nodes]);
  return (
    <svg width={L.width} height={L.height} viewBox={`0 0 ${L.width} ${L.height}`} role="group" aria-label="Citation graph">
      <text className="axis-t" x={40} y={18}>
        Node size = log citations · blue = on the spine (labelled) · lines = citations within the path · hover for titles
      </text>
      <line className="axis" x1={40} y1={L.height - 30} x2={L.width - 20} y2={L.height - 30} />
      {L.ticks.map((t) => (
        <g key={t}>
          <line className="axis" x1={L.x(t)} y1={L.height - 34} x2={L.x(t)} y2={L.height - 26} />
          <text className="axis-t" x={L.x(t)} y={L.height - 12} textAnchor="middle">
            {t}
          </text>
        </g>
      ))}
      {path.citations.map((c) => {
        const a = L.pos[c.src];
        const b = L.pos[c.dst];
        return a && b ? <line key={`${c.src}-${c.dst}`} className="gedge" x1={a.x} y1={a.y} x2={b.x} y2={b.y} /> : null;
      })}
      {path.nodes.map((n) => {
        const q = L.pos[n.id];
        const on = sel === n.id;
        return (
          <g key={n.id} className={cn("gnode", on && "sel")} tabIndex={0} role="button" aria-pressed={on} aria-label={`${n.title} (${n.year ?? "?"})${grownLabel(n)}`} data-node={n.id} onClick={() => onSelect(n.id)} onKeyDown={keyActivate(() => onSelect(n.id))}>
            <title>{n.title}</title>
            <circle className="dot" cx={q.x} cy={q.y} r={q.r} fill={n.spine ? "var(--accent)" : "var(--muted)"} opacity={on ? 1 : 0.75} />
            {(n.spine || on) && (
              <text x={q.x + q.r + 4} y={q.y + 4} fontSize={11}>
                {shortTitle(n.title).slice(0, 16)}
                {shortTitle(n.title).length > 16 ? "…" : ""}
              </text>
            )}
            <ExpandBadge x={q.x + q.r - 2} y={q.y - q.r} n={expandedCount(n.expanded)} align="start" />
          </g>
        );
      })}
    </svg>
  );
}

/** Concept map: prerequisite arrows, mastery colours (M4); the selected paper's concepts are highlighted. */
const MASTERY_KEY = [
  ["var(--line)", "not yet seen"],
  ["var(--bad)", "weak (<40%)"],
  ["var(--warn)", "learning"],
  ["var(--good)", "mastered (70%+)"],
] as const;

export function ConceptMap({ path, sel, onConcept }: { path: Path; sel: string | null; onConcept: (id: number) => void }) {
  const L = useMemo(() => conceptLayout(path.concepts, path.concept_edges), [path.concepts, path.concept_edges]);
  const selNode = path.nodes.find((n) => n.id === sel);
  const on = new Set([...(selNode?.introduces ?? []), ...(selNode?.builds_on ?? [])]);
  if (!path.concepts.length) return <p className="p-4 text-muted">No concepts yet. They're mapped when the path is built.</p>;
  return (
    <svg width={L.width} height={L.height} viewBox={`0 0 ${L.width} ${L.height}`} role="group" aria-label="Concept map">
      <defs>
        <marker id="pp-arrow" viewBox="0 0 8 8" refX={7} refY={4} markerWidth={7} markerHeight={7} orient="auto">
          <path d="M0,0 L8,4 L0,8z" fill="var(--muted)" />
        </marker>
      </defs>
      <g fontSize={11} fontFamily="var(--f-ui)" fill="var(--muted)" data-testid="mastery-legend">
        {MASTERY_KEY.map(([fill, label], i) => (
          <g key={label} transform={`translate(${18 + i * 108},0)`}>
            <circle cx={6} cy={20} r={6} fill={fill} />
            <text x={16} y={24}>
              {label}
            </text>
          </g>
        ))}
        <text x={18 + MASTERY_KEY.length * 108} y={24}>
          · arrows: prerequisite of · ring: the selected paper's concepts
        </text>
      </g>
      {L.links.map((l) => {
        const A = L.pos[l.src];
        const B = L.pos[l.dst];
        const dx = B.x - A.x;
        const dy = B.y - A.y;
        const len = Math.hypot(dx, dy) || 1;
        return <line key={`${l.src}-${l.dst}`} className="gedge" x1={A.x + (dx / len) * 16} y1={A.y + (dy / len) * 16} x2={B.x - (dx / len) * 18} y2={B.y - (dy / len) * 18} markerEnd="url(#pp-arrow)" />;
      })}
      {path.concepts.map((c) => {
        const p = L.pos[c.id];
        return (
          <g
            key={c.id}
            className={cn("cnode", c.level !== "unseen" && c.level, on.has(c.id) && "on")}
            tabIndex={0}
            role="button"
            aria-label={`Concept: ${c.name}, ${c.level === "unseen" ? "not yet seen" : `${c.level} (${Math.round((c.mastery ?? 0) * 100)}%)`}`}
            data-concept={c.id}
            data-level={c.level} onClick={() => onConcept(c.id)} onKeyDown={keyActivate(() => onConcept(c.id))}>
            <title>{`${c.description || c.name}${c.mastery !== null ? ` · mastery ${Math.round(c.mastery * 100)}%` : ""}`}</title>
            <circle cx={p.x} cy={p.y} r={14} />
            <text x={p.x} y={p.y + 30} textAnchor="middle">
              {c.name.length > 24 ? c.name.slice(0, 23) + "…" : c.name}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
