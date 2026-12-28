import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Path } from "../../lib/paths";
import type { PathExperiments as Data } from "../../lib/speed";

const state: { data: Data | undefined } = { data: undefined };
vi.mock("../../lib/speed", async (orig) => ({ ...(await orig<typeof import("../../lib/speed")>()), usePathExperiments: () => ({ data: state.data }) }));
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

describe("PathExperiments (M15 §15.7.3, M18 §18.1.1)", () => {
  it("one running: counts by status and empty weeks; no per-paper rows, and the link opens the table", () => {
    state.data = data();
    const onShowList = vi.fn();
    render(<PathExperiments p={path()} onShowList={onShowList} />);
    expect(screen.getByTestId("xp-done").textContent).toBe("0");
    expect(screen.getByTestId("xp-running").textContent).toBe("1");
    expect(screen.getByTestId("xp-papers-with").textContent).toMatch(/1 of 3/);
    expect(screen.queryByTestId("xp-paper-1")).toBeNull();
    expect(screen.queryByTestId("xp-new-2")).toBeNull();
    expect(screen.queryByTestId("xp-chip-exp-1")).toBeNull();
    fireEvent.click(screen.getByTestId("xp-show-list"));
    expect(onShowList).toHaveBeenCalledTimes(1);
  });

  it("four done on an archived path: the card still shows its weeks and the comparison", () => {
    const weeks = zeros();
    weeks[9].done = 1;
    weeks[11].done = 3;
    state.data = data({ counts: { done: 4, running: 0, planned: 0, dropped: 0 }, weeks, compare: { this_week: 3, last4: 4, prev4: 0 }, done_untimed: 1 });
    const { container } = render(<PathExperiments p={path({ archived_at: "2026-12-21T00:00:00Z" } as Partial<Path>)} onShowList={() => undefined} />);
    expect(screen.getByTestId("xp-done").textContent).toBe("4");
    expect(container.querySelectorAll(".wk i")).toHaveLength(12);
    expect(screen.getByTestId("path-experiments").textContent).toMatch(/3/);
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
