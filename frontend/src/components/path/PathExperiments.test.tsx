import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Path } from "../../lib/paths";
import type { PathExperiments as Data } from "../../lib/speed";

const state: { data: Data | undefined; prefill: unknown } = { data: undefined, prefill: undefined };
vi.mock("../../lib/speed", async (orig) => ({ ...(await orig<typeof import("../../lib/speed")>()), usePathExperiments: () => ({ data: state.data }) }));
vi.mock("../journal/StartExperiment", () => ({
  StartExperimentDrawer: ({ open, prefill }: { open: boolean; prefill?: unknown }) => {
    state.prefill = open ? prefill : undefined;
    return open ? <div data-testid="drawer" /> : null;
  },
}));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, params: _p, to: _t, ...rest }: { children: React.ReactNode; params?: unknown; to?: string }) => <a {...rest}>{children}</a>,
}));

const { PathExperiments } = await import("./PathExperiments");
const { WeekBars } = await import("../ui/weekbars");
const { ExperimentChip } = await import("../journal/ExperimentChip");

const node = (id: string, paper_id: number, title: string) => ({ id, paper_id, title, year: 2020, status: "done", passes: null });
const path = (over: Partial<Path> = {}) => ({ id: "pa", title: "JEPA and its variants", archived_at: null, nodes: [node("n1", 1, "CPC"), node("n2", 2, "I-JEPA"), node("n3", 3, "BYOL")], ...over }) as unknown as Path;
const zeros = () => Array.from({ length: 12 }, (_, i) => ({ start: `2026-10-${String(i + 1).padStart(2, "0")}`, done: 0 }));

function data(over: Partial<Data> = {}): Data {
  return {
    path_id: "pa", total_papers: 3, papers_with: 1, counts: { done: 0, running: 1, planned: 0, dropped: 1 }, done_untimed: 0, weeks: zeros(), compare: { this_week: 0, last4: 0, prev4: 0 },
    papers: [
      { paper_id: 1, node_id: "n1", finished: false, experiments: [{ id: "exp-1", title: "Pooling", state: "running", done_at: null }, { id: "exp-2", title: "Old idea", state: "dropped", done_at: null }] },
      { paper_id: 2, node_id: "n2", finished: true, experiments: [] },
      { paper_id: 3, node_id: "n3", finished: false, experiments: [] },
    ],
    ...over,
  }; // fmt: skip
}

describe("PathExperiments (M15 §15.7.3)", () => {
  it("one running: counts by status, empty weeks, the finished paper with none gets New experiment with it attached", () => {
    state.data = data();
    render(<PathExperiments p={path()} />);
    expect(screen.getByTestId("xp-done").textContent).toBe("0");
    expect(screen.getByTestId("xp-running").textContent).toBe("1");
    expect(screen.getByTestId("xp-papers-with").textContent).toMatch(/1 of 3/);
    expect(screen.getByTestId("path-experiments").textContent).toMatch(/Nothing is done yet/);
    expect(screen.getByTestId("xp-chip-exp-2").className).toMatch(/line-through/);
    expect(screen.queryByTestId("xp-new-1")).toBeNull();
    expect(screen.queryByTestId("xp-new-3")).toBeNull(); // not finished yet
    fireEvent.click(screen.getByTestId("xp-new-2"));
    expect(screen.getByTestId("drawer")).toBeTruthy();
    expect(state.prefill).toMatchObject({ papers: [{ id: 2, title: "I-JEPA" }], from: "JEPA and its variants" });
  });

  it("four done on an archived path: the card still shows its weeks and the comparison", () => {
    const weeks = zeros();
    weeks[9].done = 1;
    weeks[11].done = 3;
    const papers = data().papers.map((p, i) => ({ ...p, experiments: i === 0 ? [1, 2, 3, 4].map((k) => ({ id: `exp-d${k}`, title: `Done ${k}`, state: "done" as const, done_at: k === 4 ? null : "2026-12-20T10:00:00Z" })) : [] }));
    state.data = data({ counts: { done: 4, running: 0, planned: 0, dropped: 0 }, weeks, compare: { this_week: 3, last4: 4, prev4: 0 }, done_untimed: 1, papers });
    render(<PathExperiments p={path({ archived_at: "2026-12-21T00:00:00Z" } as Partial<Path>)} />);
    expect(screen.getByTestId("xp-done").textContent).toBe("4");
    expect(screen.getByTestId("path-experiments").textContent).toMatch(/This week: 3 so far/);
    expect(screen.getByTestId("path-experiments").textContent).toMatch(/1 marked done before this was recorded/);
    expect(screen.getByTestId("xp-chip-exp-d4").textContent).toMatch(/time not recorded/);
  });
});

describe("WeekBars and ExperimentChip", () => {
  it("draws one bar per week, zero weeks as ticks, the current week dashed only at lg", () => {
    const { container, unmount } = render(<WeekBars values={[0, 1, 0, 2]} label="done" />);
    const bars = container.querySelectorAll(".wk i");
    expect(bars).toHaveLength(4);
    expect(bars[0].getAttribute("data-zero")).toBe("true");
    expect(bars[3].getAttribute("data-cur")).toBe("true");
    expect(screen.getByText("this week")).toBeTruthy();
    unmount();
    const sm = render(<WeekBars values={[1, 2]} size="sm" label="done" />);
    expect(sm.container.querySelector("[data-cur=true]")).toBeNull();
    expect(screen.queryByText("this week")).toBeNull();
  });

  it("an experiment chip carries its status, and static ones aren't links", () => {
    const r = render(<ExperimentChip id="e1" title="Pooling" state="done" />);
    expect(r.container.querySelector("a")).not.toBeNull();
    expect(screen.getByTestId("xp-chip-e1").textContent).toMatch(/Pooling · done/);
    r.unmount();
    const s = render(<ExperimentChip id="e2" title="Static" state="running" asStatic />);
    expect(s.container.querySelector("a")).toBeNull();
  });
});
