/** The experiment graph's set helpers (docs/phases/M17.md §17.1.9): a family (everything connected by forks,
 * both ways), a line (ancestors by parent edges, descendants by child edges), the families of the whole graph,
 * and the subgraph on a set. Computed in the browser from the one `lineage` the listing returns. */
import type { Lineage, LineageNode } from "./journal";

function index(l: Lineage) {
  const parents = new Map<string, string[]>();
  const kids = new Map<string, string[]>();
  for (const [a, b] of l.edges) {
    parents.set(b, [...(parents.get(b) ?? []), a]);
    kids.set(a, [...(kids.get(a) ?? []), b]);
  }
  return { parents, kids };
}

function reach(start: string, next: (x: string) => string[], into: Set<string>): void {
  const stack = [start];
  while (stack.length) {
    const x = stack.pop()!;
    for (const y of next(x)) if (!into.has(y)) (into.add(y), stack.push(y));
  }
}

/** Everything connected to `id` by forks, both ways (its siblings and their forks included). Always holds `id`. */
export function family(l: Lineage, id: string): Set<string> {
  const { parents, kids } = index(l);
  const out = new Set([id]);
  reach(id, (x) => [...(parents.get(x) ?? []), ...(kids.get(x) ?? [])], out);
  return out;
}

/** `id`, everything it came from (parent edges only) and every fork made from it (child edges only). */
export function line(l: Lineage, id: string): Set<string> {
  const { parents, kids } = index(l);
  const out = new Set([id]);
  reach(id, (x) => parents.get(x) ?? [], out);
  reach(id, (x) => kids.get(x) ?? [], out);
  return out;
}

/** The nodes in `ids` and the edges with both ends inside. */
export function sub(l: Lineage, ids: ReadonlySet<string>): Lineage {
  return { nodes: l.nodes.filter((n) => ids.has(n.id)), edges: l.edges.filter(([a, b]) => ids.has(a) && ids.has(b)) };
}

export interface Family {
  ids: Set<string>;
  /** the oldest member with no parent inside the family */
  root: LineageNode;
  size: number;
}

const older = (a: LineageNode, b: LineageNode) => (a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : a.id < b.id ? -1 : 1);

/** The graph's families (never a single node), newest first by their most recently created member. */
export function families(l: Lineage): Family[] {
  const by = new Map(l.nodes.map((n) => [n.id, n]));
  const { parents } = index(l);
  const left = new Set(l.nodes.map((n) => n.id));
  const out: Family[] = [];
  for (const n of l.nodes) {
    if (!left.has(n.id)) continue;
    const ids = family(l, n.id);
    ids.forEach((x) => left.delete(x));
    if (ids.size < 2) continue;
    const members = [...ids].map((x) => by.get(x)).filter((x): x is LineageNode => Boolean(x));
    const roots = members.filter((m) => !(parents.get(m.id) ?? []).some((p) => ids.has(p))).sort(older);
    out.push({ ids, root: roots[0] ?? members.sort(older)[0], size: ids.size });
  }
  const newest = (f: Family) => [...f.ids].map((x) => by.get(x)?.created_at ?? "").sort().at(-1) ?? "";
  return out.sort((a, b) => (newest(a) < newest(b) ? 1 : newest(a) > newest(b) ? -1 : 0));
}
