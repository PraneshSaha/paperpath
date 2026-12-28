import { describe, expect, it } from "vitest";
import type { Path, PathNode } from "../../../lib/paths";
import { citationLayout, conceptLayout, dagLayout, edgePath, NODE_H, NODE_W, shortTitle, spineLayout, wrapTitle } from "./layout";

function node(id: string, order: number, stage: number, spine: boolean, year: number, extra: Partial<PathNode> = {}): PathNode {
  return {
    id, paper_id: order, kind: "paper", stage, stage_title: "", order, spine, anchor: false, branch_of: null, why: "", focus: "", skip: "",
    bridge: "", reason: "", stage_pinned: false, scores: {}, impl: null, impl_override: false, dataset: "", component: "", status: "locked",
    title: `Paper ${id}`, year, venue: null, authors: [], citations: 100 * (order + 1), source: "", arxiv_id: null, in_library: false,
    introduces: [], builds_on: [], unlock_hint: null, quiz: null, primary: "none", passes: null, reproduce: null, carried: null, expanded: [], ...extra,
  };
}

const P: Pick<Path, "nodes" | "edges" | "stages"> = {
  nodes: [node("a", 0, 0, true, 2014), node("pre", 1, 1, false, 2014), node("b", 2, 1, true, 2015), node("c", 3, 1, false, 2016), node("d", 4, 2, true, 2017)],
  edges: [
    { src: "a", dst: "b", kind: "spine" },
    { src: "b", dst: "d", kind: "spine" },
    { src: "b", dst: "pre", kind: "branch" }, // a prelude: read before b
    { src: "b", dst: "c", kind: "branch" },
  ],
  stages: [{ title: "Foundations", summary: "" }, { title: "Two-stage", summary: "" }, { title: "Masks", summary: "" }],
};

describe("spineLayout", () => {
  const L = spineLayout(P);
  it("places the spine left to right in reading order", () => {
    expect(L.pos.a.x).toBeLessThan(L.pos.b.x);
    expect(L.pos.b.x).toBeLessThan(L.pos.d.x);
  });
  it("points a prelude edge forward (prelude → its spine paper) and puts it before", () => {
    expect(L.edges).toContainEqual({ src: "pre", dst: "b", spine: false });
    expect(L.pos.pre.x).toBeLessThan(L.pos.b.x);
  });
  it("makes one band per stage covering its nodes, inside the canvas", () => {
    expect(L.bands.map((b) => b.title)).toEqual(["Foundations", "Two-stage", "Masks"]);
    for (const n of P.nodes) {
      const b = L.bands.find((x) => x.stage === n.stage)!;
      expect(L.pos[n.id].x).toBeGreaterThanOrEqual(b.x);
      expect(L.pos[n.id].x + NODE_W).toBeLessThanOrEqual(b.x + b.width);
    }
    expect(Math.max(...Object.values(L.pos).map((p) => p.x + NODE_W))).toBeLessThanOrEqual(L.width);
  });
});

describe("citationLayout", () => {
  it("orders by year on x and sizes by citations", () => {
    const L = citationLayout(P.nodes);
    expect(L.pos.a.x).toBeLessThan(L.pos.d.x);
    expect(L.pos.a.x).toBe(L.pos.pre.x); // same year
    expect(L.pos.a.y).not.toBe(L.pos.pre.y); // spread apart
    expect(L.pos.d.r).toBeGreaterThan(L.pos.a.r);
    expect(L.ticks).toEqual([2014, 2015, 2016, 2017]);
  });
});

describe("citationLayout gaps", () => {
  it("compresses a long empty stretch of years", () => {
    const L = citationLayout([node("old", 0, 0, true, 1998), node("a", 1, 1, true, 2014), node("b", 2, 1, true, 2015)]);
    expect(L.pos.a.x - L.pos.old.x).toBe(2 * (L.pos.b.x - L.pos.a.x));
    expect(L.ticks).toEqual([1998, 2014, 2015]);
  });
});

describe("conceptLayout", () => {
  it("is deterministic and keeps nodes apart", () => {
    const cs = [1, 2, 3, 4].map((id) => ({ id, name: `c${id}`, description: "", introduced_by: [], used_by: [], mastery: null, level: "unseen" as const }));
    const e = [{ src: 1, dst: 2 }, { src: 2, dst: 3 }];
    const a = conceptLayout(cs, e);
    const b = conceptLayout(cs, e);
    expect(a.pos).toEqual(b.pos);
    const ps = Object.values(a.pos);
    for (let i = 0; i < ps.length; i++) for (let j = i + 1; j < ps.length; j++) expect(Math.hypot(ps[i].x - ps[j].x, ps[i].y - ps[j].y)).toBeGreaterThan(30);
    expect(a.links).toEqual([{ src: 1, dst: 2 }, { src: 2, dst: 3 }]);
  });
});

describe("labels and edges", () => {
  it("shortens titles at the colon and ellipsises long ones", () => {
    expect(shortTitle("Faster R-CNN: Towards real-time object detection")).toBe("Faster R-CNN");
    expect(shortTitle("Rich feature hierarchies for accurate object detection").endsWith("…")).toBe(true);
    expect(wrapTitle("one two three four five six", 9, 2)).toEqual(["one two", "three…"]);
  });
  // the numbers in an SVG path, as [x, y] pairs, and its command letters
  const coords = (d: string) => {
    const n = d.match(/-?\d+(\.\d+)?/g)!.map(Number);
    return Array.from({ length: n.length / 2 }, (_, i) => [n[2 * i], n[2 * i + 1]] as [number, number]);
  };
  const cmds = (d: string) => d.replace(/[^A-Za-z]/g, "");

  it("curves forward from the source's right-middle to the target's left-middle", () => {
    const a = { x: 0, y: 0 };
    const b = { x: 300, y: 80 };
    const d = edgePath(a, b);
    expect(cmds(d)).toBe("MC");
    const pts = coords(d);
    expect(pts[0]).toEqual([a.x + NODE_W, a.y + NODE_H / 2]);
    expect(pts.at(-1)).toEqual([b.x, b.y + NODE_H / 2]);
    // control points sit between the boxes, so the curve leaves and arrives horizontally
    for (const [x] of pts.slice(1, -1)) {
      expect(x).toBeGreaterThan(a.x + NODE_W);
      expect(x).toBeLessThan(b.x);
    }
    expect(pts[1][1]).toBe(pts[0][1]);
    expect(pts[2][1]).toBe(pts.at(-1)![1]);
  });
  it("drops straight between box edges when they overlap in x, in either direction", () => {
    const down = coords(edgePath({ x: 0, y: 0 }, { x: 10, y: 100 }));
    expect(cmds(edgePath({ x: 0, y: 0 }, { x: 10, y: 100 }))).toBe("ML");
    expect(down[0]).toEqual([NODE_W / 2, NODE_H]); // bottom-centre of source
    expect(down[1]).toEqual([10 + NODE_W / 2, 100]); // top-centre of target
    const up = coords(edgePath({ x: 10, y: 100 }, { x: 0, y: 0 }));
    expect(up[0]).toEqual([10 + NODE_W / 2, 100]); // top-centre of source
    expect(up[1]).toEqual([NODE_W / 2, NODE_H]); // bottom-centre of target
  });
});

describe("dagLayout", () => {
  const ids = ["a", "b", "c", "d", "x", "e"];
  const edges: [string, string][] = [["a", "b"], ["a", "c"], ["c", "d"], ["x", "d"], ["d", "e"], ["a", "e"]];
  it("puts every child in a later column than each parent", () => {
    const L = dagLayout(ids, edges, 100, 30);
    for (const [p, c] of edges) {
      expect(L.rank[c]).toBeGreaterThan(L.rank[p]);
      expect(L.pos[c].x).toBeGreaterThan(L.pos[p].x);
    }
  });
  it("never overlaps two nodes and fits them all", () => {
    const many = Array.from({ length: 30 }, (_, i) => `k${i}`);
    const L = dagLayout(["r", ...many], many.map((k) => ["r", k] as [string, string]), 100, 30);
    const all = Object.values(L.pos);
    for (let i = 0; i < all.length; i++)
      for (let j = i + 1; j < all.length; j++) {
        const [p, q] = [all[i], all[j]];
        expect(Math.abs(p.x - q.x) >= 100 || Math.abs(p.y - q.y) >= 30).toBe(true);
      }
    for (const p of all) expect(p.y + 30 <= L.height && p.x + 100 <= L.width).toBe(true);
  });
});
