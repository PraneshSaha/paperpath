/** Pure layout helpers for the path views (unit-tested; no DOM). */
import dagre from "@dagrejs/dagre";
import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";
import type { Concept, Path, PathNode } from "../../../lib/paths";

export const NODE_W = 150;
export const NODE_H = 46;

export interface Pos {
  x: number;
  y: number;
}
export interface SpineLayout {
  width: number;
  height: number;
  pos: Record<string, Pos>; // top-left corner of each node box
  bands: { stage: number; x: number; width: number; title: string }[];
  edges: { src: string; dst: string; spine: boolean }[];
}

const PAD = 24;
const TOP = 30; // room for stage labels

/**
 * Path view: dagre, left → right. The spine is the main rank chain; branch papers sit above or below
 * the spine paper they hang off (preludes before it, follow-ups after). Stage bands span their nodes.
 */
export function spineLayout(p: Pick<Path, "nodes" | "edges" | "stages">): SpineLayout {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: 26, ranksep: 44, marginx: PAD, marginy: TOP });
  g.setDefaultEdgeLabel(() => ({}));
  const byId = new Map(p.nodes.map((n) => [n.id, n]));
  for (const n of p.nodes) g.setNode(n.id, { width: NODE_W, height: NODE_H });
  const edges: SpineLayout["edges"] = [];
  for (const e of p.edges) {
    const a = byId.get(e.src);
    const b = byId.get(e.dst);
    if (!a || !b) continue;
    // a prelude branch is read before its spine paper: point the edge forward in reading order
    const [s, d] = e.kind === "branch" && b.order < a.order ? [e.dst, e.src] : [e.src, e.dst];
    g.setEdge(s, d, { weight: e.kind === "spine" ? 8 : 1, minlen: 1 });
    edges.push({ src: s, dst: d, spine: e.kind === "spine" });
  }
  dagre.layout(g);
  const pos: Record<string, Pos> = {};
  let maxX = 0;
  let maxY = 0;
  for (const n of p.nodes) {
    const v = g.node(n.id);
    pos[n.id] = { x: v.x - NODE_W / 2, y: v.y - NODE_H / 2 };
    maxX = Math.max(maxX, v.x + NODE_W / 2);
    maxY = Math.max(maxY, v.y + NODE_H / 2);
  }
  const bands = stageBands(p.nodes, pos, p.stages);
  return { width: Math.ceil(maxX + PAD), height: Math.ceil(maxY + PAD + 18), pos, bands, edges };
}

function stageBands(nodes: PathNode[], pos: Record<string, Pos>, stages: Path["stages"]): SpineLayout["bands"] {
  const by = new Map<number, number[]>();
  for (const n of nodes) {
    const xs = by.get(n.stage) ?? [];
    xs.push(pos[n.id].x);
    by.set(n.stage, xs);
  }
  return [...by.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([stage, xs]) => {
      const x = Math.min(...xs) - 10;
      return { stage, x, width: Math.max(...xs) + NODE_W + 10 - x, title: stages[stage]?.title || `Stage ${stage + 1}` };
    });
}

/** A smooth left-to-right connector between two boxes (falls back to vertical when they overlap in x). */
export function edgePath(a: Pos, b: Pos, w = NODE_W, h = NODE_H): string {
  const x1 = a.x + w;
  const y1 = a.y + h / 2;
  const x2 = b.x;
  const y2 = b.y + h / 2;
  if (x2 <= x1) {
    const down = b.y > a.y;
    return `M${a.x + w / 2},${a.y + (down ? h : 0)} L${b.x + w / 2},${b.y + (down ? 0 : h)}`;
  }
  const mx = (x1 + x2) / 2;
  return `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
}

/**
 * Citation view: x = year, radius = log citations, y spreads papers of the same year apart.
 * Long empty stretches are compressed (consecutive years in the path sit at most two steps apart), so
 * one old foundation paper doesn't squeeze everything else into a corner; the axis labels real years.
 */
export function citationLayout(nodes: PathNode[], minWidth = 720, height = 380) {
  const STEP = 104; // room for a short label between neighbouring years
  const left = 60;
  const yrs = [...new Set(nodes.map((n) => n.year).filter((y): y is number => Boolean(y)))].sort((a, b) => a - b);
  if (!yrs.length) yrs.push(2000);
  const at = new Map<number, number>();
  let cx = left;
  yrs.forEach((y, i) => {
    if (i) cx += STEP * Math.min(2, y - yrs[i - 1]);
    at.set(y, cx);
  });
  const x = (yr: number) => at.get(yr) ?? left;
  const width = Math.max(minWidth, cx + 200);
  const lanes = new Map<number, number>();
  const pos: Record<string, Pos & { r: number }> = {};
  for (const n of [...nodes].sort((a, b) => a.order - b.order)) {
    const yr = n.year ?? yrs[0];
    const k = lanes.get(yr) ?? 0;
    lanes.set(yr, k + 1);
    const lane = k % 2 === 0 ? k / 2 : -(k + 1) / 2; // 0, -1, 1, -2, …
    pos[n.id] = { x: x(yr), y: height / 2 - 10 + lane * 46, r: 5 + Math.log10(Math.max(1, n.citations ?? 1)) * 2.6 };
  }
  // label every year that has papers, thinned so labels stay ≥ 40px apart
  const ticks: number[] = [];
  for (const y of yrs) if (!ticks.length || x(y) - x(ticks[ticks.length - 1]) >= 40) ticks.push(y);
  return { width, height, pos, ticks, x };
}

interface CNode extends SimulationNodeDatum {
  id: number;
}

/** Concept map: a deterministic force layout (prerequisite edges pull, everything repels). */
export function conceptLayout(concepts: Concept[], edges: { src: number; dst: number }[], width = 960, height = 420) {
  const nodes: CNode[] = concepts.map((c, i) => ({ id: c.id, x: width / 2 + Math.cos(i) * 40 * Math.sqrt(i + 1), y: height / 2 + Math.sin(i) * 40 * Math.sqrt(i + 1) }));
  const ids = new Set(nodes.map((n) => n.id));
  const kept = edges.filter((e) => ids.has(e.src) && ids.has(e.dst));
  const links = kept.map((e) => ({ source: e.src, target: e.dst })); // d3 replaces these ids with node objects
  const sim = forceSimulation(nodes)
    .force("link", forceLink<CNode, { source: number; target: number }>(links).id((d) => d.id).distance(90).strength(0.4))
    .force("charge", forceManyBody().strength(-160))
    .force("collide", forceCollide(42))
    .force("x", forceX(width / 2).strength(0.01))
    .force("y", forceY(height / 2).strength(0.12)) // spread sideways rather than into a tall chain
    .force("center", forceCenter(width / 2, height / 2))
    .stop();
  for (let i = 0; i < 300; i++) sim.tick();
  const xs = nodes.map((n) => n.x ?? 0);
  const ys = nodes.map((n) => n.y ?? 0);
  const minX = Math.min(...xs, 0);
  const minY = Math.min(...ys, 0);
  const pos: Record<number, Pos> = {};
  for (const n of nodes) pos[n.id] = { x: (n.x ?? 0) - minX + 60, y: (n.y ?? 0) - minY + 50 };
  const w = Math.max(width, Math.max(...Object.values(pos).map((p) => p.x), 0) + 80);
  const h = Math.max(260, Math.max(...Object.values(pos).map((p) => p.y), 0) + 60);
  return { width: Math.ceil(w), height: Math.ceil(h), pos, links: kept.map((e) => ({ src: e.src, dst: e.dst })) };
}

/** Wrap a title into at most `lines` lines of ~`chars` characters, ellipsising the last. */
export function wrapTitle(t: string, chars = 20, lines = 1): string[] {
  const words = t.split(/\s+/);
  const out: string[] = [];
  let cur = "";
  for (const w of words) {
    if ((cur + " " + w).trim().length > chars && cur) {
      out.push(cur);
      cur = w;
      if (out.length === lines) break;
    } else cur = (cur + " " + w).trim();
  }
  if (out.length < lines && cur) out.push(cur);
  const used = out.join(" ").length;
  if (used < t.length && out.length) out[out.length - 1] = out[out.length - 1].slice(0, chars - 1).replace(/\s+$/, "") + "…";
  return out;
}

/** A short label for a node box: the part before a colon ("Faster R-CNN"), else the start. */
export function shortTitle(t: string): string {
  const head = t.split(/[:—]/)[0].trim();
  return head.length <= 22 ? head : wrapTitle(head, 21, 1)[0];
}

export interface DagLayout {
  width: number;
  height: number;
  /** top-left corner of each node box */
  pos: Record<string, Pos>;
  /** an experiment's column: 1 + its deepest parent's (0 with none) */
  rank: Record<string, number>;
}

/**
 * A generic left → right DAG (the experiment graph, M17): columns by generation (1 + the deepest parent's), rows by
 * dagre so edges cross little. `w`/`h` are the node box size.
 */
export function dagLayout(ids: string[], edges: [string, string][], w = NODE_W, h = NODE_H, gapX = 56, gapY = 14): DagLayout {
  const known = new Set(ids);
  const kept = edges.filter(([a, b]) => known.has(a) && known.has(b));
  const parents = new Map<string, string[]>();
  for (const [a, b] of kept) parents.set(b, [...(parents.get(b) ?? []), a]);
  const rank: Record<string, number> = {};
  const rankOf = (id: string, seen = new Set<string>()): number => {
    if (rank[id] !== undefined) return rank[id];
    if (seen.has(id)) return 0; // a cycle can't be stored; never loop on bad data
    seen.add(id);
    const ps = parents.get(id) ?? [];
    return (rank[id] = ps.length ? 1 + Math.max(...ps.map((p) => rankOf(p, seen))) : 0);
  };
  ids.forEach((id) => rankOf(id));
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: gapY, ranksep: gapX, marginx: 0, marginy: 0 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const id of ids) g.setNode(id, { width: w, height: h });
  for (const [a, b] of kept) g.setEdge(a, b, { minlen: Math.max(1, rank[b] - rank[a]) });
  dagre.layout(g);
  // rows from dagre within each column, packed so nodes in a column never overlap
  const cols = new Map<number, string[]>();
  for (const id of ids) cols.set(rank[id], [...(cols.get(rank[id]) ?? []), id]);
  const pos: Record<string, Pos> = {};
  let height = 0;
  for (const [c, xs] of cols) {
    xs.sort((a, b) => g.node(a).y - g.node(b).y);
    let next = 0;
    for (const id of xs) {
      const y = Math.max(next, Math.round(g.node(id).y - h / 2));
      pos[id] = { x: c * (w + gapX), y };
      next = y + h + gapY;
      height = Math.max(height, y + h);
    }
  }
  const width = ids.length ? (Math.max(...ids.map((id) => rank[id])) + 1) * (w + gapX) - gapX : 0;
  return { width, height, pos, rank };
}
