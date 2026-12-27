import { describe, expect, it } from "vitest";
import type { Lineage, LineageNode } from "./journal";
import { families, family, line, sub } from "./lineage";

const n = (id: string, t: number, deleted = false): LineageNode => ({ id, title: id.toUpperCase(), status: "planned", deleted, created_at: `2026-12-${String(t).padStart(2, "0")}T00:00:00Z` });
// a → b, a → c (siblings), c → d, x → d (d has two parents), d → e; separate: p → q
const G: Lineage = {
  nodes: [n("a", 1), n("b", 2), n("c", 3), n("x", 4), n("d", 5), n("e", 6), n("p", 7), n("q", 8), n("lone", 9)],
  edges: [["a", "b"], ["a", "c"], ["c", "d"], ["x", "d"], ["d", "e"], ["p", "q"]],
};

describe("lineage sets", () => {
  it("a family holds siblings, other parents and their forks; a line leaves siblings out", () => {
    expect([...family(G, "b")].sort()).toEqual(["a", "b", "c", "d", "e", "x"]);
    const l = line(G, "c");
    expect(l.has("a") && l.has("d") && l.has("e")).toBe(true);
    expect(l.has("b")).toBe(false); // sibling
    expect(l.has("x")).toBe(false); // a co-parent of a descendant is not an ancestor of c
    expect([...line(G, "d")].sort()).toEqual(["a", "c", "d", "e", "x"]);
  });
  it("every node's line sits inside its family, and both hold the node", () => {
    for (const { id } of G.nodes) {
      const f = family(G, id);
      for (const x of line(G, id)) expect(f.has(x)).toBe(true);
      expect(f.has(id) && line(G, id).has(id)).toBe(true);
    }
  });
  it("deep chains are followed to the end", () => {
    const ids = Array.from({ length: 40 }, (_, i) => `c${i}`);
    const chain: Lineage = { nodes: ids.map((id, i) => n(id, (i % 28) + 1)), edges: ids.slice(1).map((id, i) => [ids[i], id] as [string, string]) };
    expect(line(chain, "c20").size).toBe(40);
  });
  it("families partition the graph without single nodes, newest first; sub keeps only inner edges", () => {
    const fs = families(G);
    expect(fs.map((f) => f.size)).toEqual([2, 6]); // p's family has the newest member
    expect(fs[1].root.id).toBe("a");
    const all = fs.flatMap((f) => [...f.ids]);
    expect(new Set(all).size).toBe(all.length);
    expect(all).not.toContain("lone");
    const s = sub(G, new Set(["c", "d", "x"]));
    expect(s.edges.every(([a, b]) => ["c", "d", "x"].includes(a) && ["c", "d", "x"].includes(b))).toBe(true);
    expect(s.edges).toHaveLength(2);
  });
});
