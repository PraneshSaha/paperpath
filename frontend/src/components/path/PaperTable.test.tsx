import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Path } from "../../lib/paths";
import type { PathExperiments as Data } from "../../lib/speed";

const state: { data: Data | undefined; pending: boolean; enabled: boolean[]; prefill: unknown } = { data: undefined, pending: false, enabled: [], prefill: undefined };
vi.mock("../../lib/speed", async (orig) => ({
  ...(await orig<typeof import("../../lib/speed")>()),
  usePathExperiments: (_id: string, o?: { enabled?: boolean }) => {
    state.enabled.push(o?.enabled ?? true);
    return o?.enabled === false ? { data: undefined, isPending: true } : { data: state.data, isPending: state.pending };
  },
}));
vi.mock("../journal/StartExperiment", () => ({
  StartExperimentDrawer: ({ open, prefill }: { open: boolean; prefill?: unknown }) => {
    state.prefill = open ? prefill : undefined;
    return open ? <div data-testid="drawer" /> : null;
  },
}));
vi.mock("./Primary", () => ({ PrimaryControl: () => <span />, PassDots: () => <span /> }));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, params: _p, to: _t, ...rest }: { children: React.ReactNode; params?: unknown; to?: string }) => <a {...rest}>{children}</a>,
}));

const { PaperTable } = await import("./PaperTable");

const grown = (status: string) => ({ id: `path-${status}`, title: "CPC → x", status, done: 0, total: 5, direction: "x" });
const node = (id: string, paper_id: number, title: string, extra: object = {}) => ({ id, paper_id, title, year: 2020, status: "done", passes: null, primary: "none", spine: true, stage: 0, scores: {}, carried: null, expanded: [], ...extra });
const path = (over: Partial<Path> = {}) =>
  ({
    id: "pa", title: "JEPA and its variants", status: "active", weights: null,
    nodes: [node("n1", 1, "CPC"), node("n2", 2, "I-JEPA"), node("n3", 3, "BYOL"), node("n4", 4, "DINO", { expanded: [grown("active"), grown("failed")] })],
    ...over,
  }) as unknown as Path; // fmt: skip

function data(): Data {
  return {
    path_id: "pa", total_papers: 4, papers_with: 1, counts: { done: 0, running: 1, planned: 0, dropped: 1 }, done_untimed: 0, weeks: [], compare: { this_week: 0, last4: 0, prev4: 0 },
    papers: [
      { paper_id: 1, node_id: "n1", finished: false, experiments: [{ id: "exp-1", title: "Pooling", state: "running", done_at: null }] },
      { paper_id: 2, node_id: "n2", finished: true, experiments: [] },
      { paper_id: 3, node_id: "n3", finished: false, experiments: [] },
      { paper_id: 4, node_id: "n4", finished: false, experiments: [] },
    ],
  }; // fmt: skip
}

beforeEach(() => {
  state.data = data();
  state.pending = false;
  state.enabled = [];
  state.prefill = undefined;
});

describe("PaperTable (M18 §18.1.2)", () => {
  it("rows carry path-row ids; the Experiments column holds chips, New experiment and the expansions chip", () => {
    render(<PaperTable p={path()} sel={null} onSelect={() => undefined} />);
    for (const id of [1, 2, 3, 4]) expect(screen.getByTestId(`path-row-${id}`)).toBeTruthy();
    expect(screen.getByTestId("xp-paper-1").querySelector("[data-testid=xp-chip-exp-1]")).not.toBeNull();
    expect(screen.queryByTestId("xp-new-1")).toBeNull();
    fireEvent.click(screen.getByTestId("xp-new-2"));
    expect(state.prefill).toMatchObject({ papers: [{ id: 2, title: "I-JEPA" }], from: "JEPA and its variants" });
    // the failed expansion is out of the count
    expect(screen.getByTestId("xp-paper-4").querySelector("[data-testid=expanded-chip]")?.getAttribute("data-count")).toBe("1");
  });

  it('"none yet" only when the cell is otherwise empty, and not while loading', () => {
    const { unmount } = render(<PaperTable p={path()} sel={null} onSelect={() => undefined} />);
    const none = (id: number) => /none yet/.test(screen.getByTestId(`xp-paper-${id}`).textContent ?? "");
    expect([none(1), none(2), none(3), none(4)]).toEqual([false, false, true, false]);
    unmount();
    state.data = undefined;
    state.pending = true;
    render(<PaperTable p={path()} sel={null} onSelect={() => undefined} />);
    expect(none(3)).toBe(false);
  });

  it("a click inside the cell doesn't select the row; elsewhere it does", () => {
    const onSelect = vi.fn();
    render(<PaperTable p={path()} sel={null} onSelect={onSelect} />);
    fireEvent.click(screen.getByTestId("xp-chip-exp-1"));
    fireEvent.click(screen.getByTestId("xp-paper-3"));
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("path-row-3").querySelector("td") as HTMLElement);
    expect(onSelect).toHaveBeenCalledWith("n3");
  });

  it("a draft has no column and asks for no experiments", () => {
    render(<PaperTable p={path({ status: "draft" })} sel={null} onSelect={() => undefined} />);
    expect(screen.queryByTestId("xp-paper-1")).toBeNull();
    expect(state.enabled.every((e) => e === false)).toBe(true);
  });
});
