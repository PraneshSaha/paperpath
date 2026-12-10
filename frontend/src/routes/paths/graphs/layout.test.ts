import { describe, expect, it } from "vitest";
import type { Path, PathNode } from "../../../lib/paths";
import { citationLayout, conceptLayout, edgePath, NODE_W, shortTitle, spineLayout, wrapTitle } from "./layout";

function node(id: string, order: number, stage: number, spine: boolean, year: number, extra: Partial<PathNode> = {}): PathNode {
  return {
    id, paper_id: order, kind: "paper", stage, stage_title: "", order, spine, anchor: false, branch_of: null, why: "", focus: "", skip: "",
    bridge: "", reason: "", stage_pinned: false, scores: {}, impl: null, impl_override: false, dataset: "", component: "", status: "locked",
    title: `Paper ${id}`, year, venue: null, authors: [], citations: 100 * (order + 1), source: "", arxiv_id: null, in_library: false,
    introduces: [], builds_on: [], unlock_hint: null, quiz: null, ...extra,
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
  it("draws a curve forward and a straight drop when boxes overlap in x", () => {
    expect(edgePath({ x: 0, y: 0 }, { x: 300, y: 0 })).toMatch(/^M150,23 C/);
    expect(edgePath({ x: 0, y: 0 }, { x: 10, y: 100 })).toMatch(/^M75,46 L85,100$/);
  });
});
