import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Lineage, LineageNode } from "../../lib/journal";
import { ExperimentGraph, ExperimentGraphCard, outlineRows } from "./ExperimentGraph";

let narrow = false;
vi.mock("../../lib/useMediaQuery", () => ({ useMediaQuery: () => narrow }));

const n = (id: string, t: number, over: Partial<LineageNode> = {}): LineageNode => ({ id, title: `Exp ${id}`, status: "done", deleted: false, created_at: `2026-12-0${t}T00:00:00Z`, ...over });
// gone (removed) → a; a → b, a → c; c → d, b → d
const G: Lineage = { nodes: [n("gone", 1, { deleted: true }), n("a", 2), n("b", 3), n("c", 4), n("d", 5, { status: "running" })], edges: [["gone", "a"], ["a", "b"], ["a", "c"], ["c", "d"], ["b", "d"]] };

describe("ExperimentGraph", () => {
  it("draws every node; the current one isn't a link, a removed one is dashed and not a link; others open", () => {
    narrow = false;
    const open = vi.fn();
    const { container } = render(<ExperimentGraph lineage={G} here="a" onOpen={open} />);
    const here = container.querySelector('[data-node="a"]')!;
    expect(here.getAttribute("aria-current")).toBe("page");
    expect(here.getAttribute("aria-label")).toMatch(/this experiment/);
    expect(here.getAttribute("tabindex")).toBeNull();
    const gone = container.querySelector('[data-node="gone"]')!;
    expect(gone.classList.contains("del")).toBe(true);
    expect(gone.getAttribute("tabindex")).toBeNull();
    expect(container.querySelector('[data-edge="gone>a"]')!.classList.contains("del")).toBe(true);
    fireEvent.click(here);
    fireEvent.click(gone);
    expect(open).not.toHaveBeenCalled();
    fireEvent.keyDown(container.querySelector('[data-node="d"]')!, { key: "Enter" });
    expect(open).toHaveBeenCalledWith("d");
    // generations run left to right
    const rank = (id: string) => Number(container.querySelector(`[data-node="${id}"]`)!.getAttribute("data-rank"));
    for (const [p, c] of G.edges) expect(rank(c)).toBeGreaterThan(rank(p));
  });
  it("at phone width is an outline: each under its first parent, other parents as 'also from'", () => {
    narrow = true;
    render(<ExperimentGraph lineage={G} here="c" onOpen={() => {}} />);
    const list = screen.getByTestId("graph-outline");
    const d = list.querySelector('[data-node="d"]')!;
    expect(d.textContent).toMatch(/also from Exp b/);
    expect(within(list).getByText("Exp c").closest("[aria-current]")).toBeTruthy();
    expect(list.querySelector('[data-node="gone"] s')).toBeTruthy();
    const rows = outlineRows(G);
    expect(rows.map((r) => r.node.id).sort()).toEqual(G.nodes.map((x) => x.id).sort());
    const depth = Object.fromEntries(rows.map((r) => [r.node.id, r.depth]));
    expect(depth.d).toBeGreaterThan(depth.c);
  });
  it("caps a big family and names the rest", () => {
    narrow = false;
    const ids = Array.from({ length: 64 }, (_, i) => `k${i}`);
    const big: Lineage = { nodes: [n("r", 1), ...ids.map((id) => n(id, 2))], edges: ids.map((id) => ["r", id] as [string, string]) };
    const { container } = render(<ExperimentGraph lineage={big} onOpen={() => {}} />);
    expect(container.querySelectorAll("[data-node]").length).toBe(60);
    expect(screen.getByText(/and 5 more/)).toBeTruthy();
  });
});

describe("ExperimentGraphCard", () => {
  it("toggles between the whole family and its line, with counts and a scope note", () => {
    narrow = false;
    const { container } = render(<ExperimentGraphCard lineage={G} here="b" title="Experiment graph" onOpen={() => {}} />);
    expect(screen.getByRole("button", { name: /Whole family · 5/ })).toBeTruthy();
    expect(container.querySelector('[data-node="c"]')).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Its line only · 4/ }));
    expect(container.querySelector('[data-node="c"]')).toBeNull(); // a sibling
    expect(screen.getByTestId("graph-scope-note").textContent).toMatch(/Siblings are left out/);
  });
});
