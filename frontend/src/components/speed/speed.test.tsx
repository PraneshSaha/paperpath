import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LearningSpeed, Milestones, PaperTime, PassTime, Segment, SpeedExperiment, SpeedPaper, Trend } from "../../lib/speed";

const state: { data: LearningSpeed | undefined } = { data: undefined };
vi.mock("../../lib/speed", async (orig) => ({ ...(await orig<typeof import("../../lib/speed")>()), useLearningSpeed: () => ({ data: state.data }) }));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, params: _p, to: _t, search: _s, ...rest }: { children: React.ReactNode; params?: unknown; to?: string; search?: unknown }) => <a {...rest}>{children}</a>,
  useNavigate: () => vi.fn(),
}));

const { LearningSpeedCard } = await import("./LearningSpeedCard");
const { PassTimeline, paperTimeLine } = await import("./PassTimeline");
const { MilestoneStrip } = await import("./MilestoneStrip");

const H = 3600;
const iso = (h: number) => new Date(Date.UTC(2026, 11, 19, 12) + h * H * 1000).toISOString();
const pass = (n: number, over: Partial<PassTime> = {}): PassTime => ({ n, state: "open", active_s: 0, started_at: null, done_at: null, elapsed_s: null, partial: false, recorded: false, ...over });
const donePass = (n: number, h: number, start: number, over: Partial<PassTime> = {}) => pass(n, { state: "done", active_s: h * H, started_at: iso(start), done_at: iso(start + 10), elapsed_s: 10 * H, recorded: true, ...over });
const noTrend = (n = 0): Trend => ({ values: [], n, median: null, first3: null, latest3: null });

function paper(id: number, short: string, passes: PassTime[]): SpeedPaper {
  const all = passes.every((q) => q.state === "done");
  const cur = passes.find((q) => q.state === "current");
  return { paper_id: id, title: `${short} full title`, short, state: all ? "done" : "in_progress", current_pass: cur?.n ?? null, first_at: iso(0), done_at: all ? iso(60) : null, active_s: passes.reduce((x, q) => x + q.active_s, 0), elapsed_s: 50 * H, passes };
}

function speedOf(papers: SpeedPaper[], over: Partial<LearningSpeed> = {}): LearningSpeed {
  const trend = ([1, 2, 3, 4, 5, "e2e"] as const).map((p) => {
    const vals = papers
      .filter((x) => (p === "e2e" ? x.state === "done" && x.passes.every((q) => !q.partial && q.recorded) : x.passes[p - 1].state === "done" && !x.passes[p - 1].partial && x.passes[p - 1].recorded))
      .map((x) => ({ paper_id: x.paper_id, active_s: p === "e2e" ? x.active_s : x.passes[p - 1].active_s, elapsed_s: 10 * H }));
    const t: Trend = { ...noTrend(vals.length), values: vals };
    if (vals.length === 3) t.median = { active_s: vals[1].active_s, elapsed_s: 10 * H };
    if (vals.length > 3) {
      t.first3 = { active_s: vals[1].active_s, elapsed_s: 10 * H };
      t.latest3 = { active_s: vals[vals.length - 2].active_s, elapsed_s: 10 * H };
    }
    return { pass: p, ...t };
  });
  const current = papers.filter((p) => p.current_pass).map((p) => ({ paper_id: p.paper_id, pass: p.current_pass!, active_s: p.passes[p.current_pass! - 1].active_s, started_at: iso(100) }));
  return { papers, trend, current, experiments: { items: [], trend: [], paths: { total_done: 0, total_running: 0, rows: [] } }, ...over };
}

const cpc = () => paper(1798, "CPC", [donePass(1, 0.5, 0), donePass(2, 3.6, 12), donePass(3, 0.47, 30, { partial: true }), pass(4, { state: "current", active_s: 6 * 60, started_at: iso(50), recorded: true }), pass(5)]);

describe("LearningSpeedCard (M15 §15.1.6, §15.1.7)", () => {
  beforeEach(() => (state.data = undefined));

  it("no primary paper started: the empty state, and no per-path table", () => {
    state.data = speedOf([], { experiments: { items: [], trend: [], paths: { total_done: 0, total_running: 0, rows: [{ path_id: "p", title: "Path", done: 0, running: 0, papers_with: 0, total_papers: 3, weeks: Array(12).fill(0) }] } } });
    render(<LearningSpeedCard />);
    expect(screen.getByTestId("learning-speed").textContent).toMatch(/Once you start a primary paper's passes/);
    expect(screen.queryByTestId("exp-per-path")).toBeNull();
  });

  it("one paper in progress: its pass on the top line, values without a median, the reading-only pass left out", () => {
    state.data = speedOf([cpc()]);
    render(<LearningSpeedCard />);
    const now = screen.getByTestId("speed-now");
    expect(now.textContent).toMatch(/CPC · Pass 4/);
    expect(now.textContent).not.toMatch(/more/);
    expect(screen.getByTestId("trend-2").textContent).toMatch(/1 of 3 papers/);
    const p3 = screen.getByTestId("trend-3");
    expect(within(p3).getByText(/reading only/).className).toMatch(/sp-out/);
    expect(screen.getByTestId("trend-4").textContent).toMatch(/in progress/);
    expect(screen.getByTestId("speed-few").textContent).toMatch(/So far: 1/);
  });

  it("two papers in progress: the most recent on top and +1 more; both have bars", () => {
    const ijepa = paper(1685, "I-JEPA", [pass(1, { state: "current", active_s: 80 * 60, started_at: iso(-30), recorded: true }), pass(2), pass(3), pass(4), pass(5)]);
    state.data = speedOf([cpc(), ijepa]);
    render(<LearningSpeedCard />);
    expect(screen.getByTestId("speed-now").textContent).toMatch(/CPC[\s\S]*\+1 more/);
    expect(within(screen.getByTestId("speed-bars")).getAllByRole("button")).toHaveLength(2);
  });

  it("a done pass with no slots says no time recorded and stays out", () => {
    const p = paper(5, "Old", [donePass(1, 0, 0, { active_s: 0, recorded: false, started_at: null, elapsed_s: null }), pass(2, { state: "current", active_s: 600, started_at: iso(1), recorded: true }), pass(3), pass(4), pass(5)]);
    state.data = speedOf([p]);
    render(<LearningSpeedCard />);
    expect(screen.getByTestId("trend-1").textContent).toMatch(/no time recorded/);
    expect(screen.getByTestId("trend-1").textContent).toMatch(/0 of 3/);
  });

  it("four finished papers: first 3 → latest 3, green when faster, and the Elapsed toggle switches every number", () => {
    const four = [10, 8, 6, 4].map((h, i) => paper(i + 1, `P${i + 1}`, [1, 2, 3, 4, 5].map((n) => donePass(n, h / 5, n * 12))));
    state.data = speedOf(four);
    render(<LearningSpeedCard />);
    const row = screen.getByTestId("trend-1");
    expect(row.textContent).toMatch(/→/);
    expect(row.querySelector(".sp-faster")).not.toBeNull();
    expect(screen.queryByTestId("speed-few")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Elapsed days" }));
    expect(screen.getByTestId("trend-1").textContent).toMatch(/h|days/);
    expect(screen.getByTestId("trend-1").textContent).not.toMatch(/min/);
  });

  it("the Experiments section with 1 and with 4 experiments, and the per-path table with a No path row", () => {
    const seg = (name: Segment["name"], over: Partial<Segment> = {}): Segment => ({ name, active_s: null, elapsed_s: null, open: false, partial: false, approx: false, counts: false, ...over });
    const xp = (i: number, over: Partial<SpeedExperiment> = {}): SpeedExperiment => ({
      id: `exp-${i}`, title: `Experiment ${i}`, coding_at: iso(0), coding_approx: false, first_run_at: iso(2), first_run_kind: "cell", done_at: iso(10), status: "done",
      segments: [seg("coding_run", { active_s: (6 - i) * 600, elapsed_s: 2 * H, counts: true }), seg("run_done", { active_s: 3600, elapsed_s: 8 * H, counts: true }), seg("total", { active_s: 4000, elapsed_s: 10 * H, counts: true })],
      before_coding_s: 0, not_recorded: [], recording_from: iso(-100), ...over,
    }); // fmt: skip
    const one = xp(1, { status: "running", done_at: null, segments: [seg("coding_run"), seg("run_done", { elapsed_s: 25 * H, open: true, partial: true }), seg("total")], coding_at: null, not_recorded: ["coding"] });
    const rows = [
      { path_id: "pa", title: "JEPA and its variants", done: 0, running: 1, papers_with: 1, total_papers: 23, weeks: Array(12).fill(0) },
      { path_id: null, title: "No path", done: 1, running: 0, papers_with: null, total_papers: null, weeks: [...Array(11).fill(0), 1] },
    ];
    state.data = speedOf([cpc()], { experiments: { items: [one], trend: (["coding_run", "run_done", "total"] as const).map((s) => ({ segment: s, ...noTrend() })), paths: { total_done: 1, total_running: 1, rows } } });
    const r = render(<LearningSpeedCard />);
    expect(screen.getByTestId("exp-trend").textContent).toMatch(/not recorded/);
    expect(screen.getByTestId("exp-trend").textContent).toMatch(/in progress/);
    expect(screen.getByTestId("xp-row-none").textContent).toMatch(/No path/);
    expect(screen.getByTestId("xp-row-pa").textContent).toMatch(/1\/23/);
    expect(screen.getByTestId("xp-row-pa").textContent).toMatch(/none done yet/);
    r.unmount();
    const items = [1, 2, 3, 4].map((i) => xp(i));
    const vals = items.map((x) => ({ experiment_id: x.id, active_s: x.segments[0].active_s!, elapsed_s: 2 * H }));
    const t: Trend = { values: vals, n: 4, median: null, first3: { active_s: vals[1].active_s, elapsed_s: 2 * H }, latest3: { active_s: vals[2].active_s, elapsed_s: 2 * H } };
    state.data = speedOf([cpc()], { experiments: { items, trend: [{ segment: "coding_run", ...t }, { segment: "run_done", ...noTrend() }, { segment: "total", ...noTrend() }], paths: { total_done: 4, total_running: 0, rows: [] } } });
    render(<LearningSpeedCard />);
    expect(screen.getByTestId("trend-coding_run").textContent).toMatch(/first 3 → latest 3/);
    expect(screen.getAllByTestId(/^xp-chip-/)).toHaveLength(4);
  });
});

describe("PassTimeline (M15 §15.1.6)", () => {
  const time = (passes: PassTime[], done = false): PaperTime => ({ active_s: passes.reduce((x, q) => x + q.active_s, 0), elapsed_s: 60 * H, first_at: iso(0), done_at: done ? iso(60) : null, state: done ? "done" : "in_progress", passes });

  it("done passes as bars, the current one dashed to now, a partial one marked, an open one not started", () => {
    const t = time([donePass(1, 0.5, 0), donePass(2, 3.6, 12), donePass(3, 0.47, 30, { partial: true }), pass(4, { state: "current", active_s: 360, started_at: iso(50), recorded: true }), pass(5)]);
    render(<PassTimeline time={t} now={Date.parse(iso(60))} />);
    expect(screen.getByTestId("tl-3").textContent).toMatch(/reading only/);
    expect(screen.getByTestId("tl-4").querySelector(".sp-cur")).not.toBeNull();
    expect(screen.getByTestId("tl-4").textContent).toMatch(/so far/);
    expect(screen.getByTestId("tl-5").textContent).toMatch(/not started/);
    expect(paperTimeLine(t)).toMatch(/so far/);
    expect(paperTimeLine(t)).toMatch(/pass 3 reading only/);
  });

  it("a finished paper says Done in, and a pass with no slots says so", () => {
    const t = time([donePass(1, 0, 0, { active_s: 0, recorded: false, started_at: null, elapsed_s: null }), ...[2, 3, 4, 5].map((n) => donePass(n, 1, n * 10))], true);
    render(<PassTimeline time={t} now={Date.parse(iso(70))} />);
    expect(screen.getByTestId("tl-1").textContent).toMatch(/no time recorded/);
    expect(paperTimeLine(t)).toMatch(/^Done in/);
  });
});

describe("MilestoneStrip (M15 §15.6.3)", () => {
  const seg = (name: Segment["name"], over: Partial<Segment> = {}): Segment => ({ name, active_s: null, elapsed_s: null, open: false, partial: false, approx: false, counts: false, ...over });
  const m = (over: Partial<Milestones> = {}): Milestones => ({ coding_at: null, coding_approx: false, first_run_at: null, first_run_kind: null, done_at: null, status: "planned", segments: [seg("coding_run"), seg("run_done"), seg("total")], before_coding_s: 0, not_recorded: [], recording_from: iso(-1), ...over });
  const steps = () => ["ms-coding", "ms-run", "ms-done"].map((id) => screen.getByTestId(id).dataset.state);

  it("nothing yet: three not-yets", () => {
    render(<MilestoneStrip m={m()} />);
    expect(steps()).toEqual(["off", "off", "off"]);
    expect(screen.getByTestId("milestones").textContent).toMatch(/not yet/);
  });
  it("coding only, with the open segment's time so far", () => {
    render(<MilestoneStrip m={m({ coding_at: iso(0), segments: [seg("coding_run", { active_s: 1800, elapsed_s: 2 * H, open: true }), seg("run_done"), seg("total", { active_s: 1800, elapsed_s: 2 * H, open: true })] })} />);
    expect(steps()).toEqual(["on", "off", "off"]);
    expect(screen.getByTestId("ms-seg-coding_run").textContent).toMatch(/so far/);
  });
  it("approximate coding says it was edited outside the app", () => {
    render(<MilestoneStrip m={m({ coding_at: iso(0), coding_approx: true, first_run_at: iso(0), first_run_kind: "run", status: "running" })} />);
    expect(screen.getByTestId("ms-coding").textContent).toMatch(/edited outside the app/);
    expect(screen.getByTestId("ms-run").textContent).toMatch(/command run/);
  });
  it("not recorded: started coding unknown, first run from the cell's request time", () => {
    render(<MilestoneStrip m={m({ first_run_at: iso(-5), first_run_kind: "cell", status: "running", not_recorded: ["coding"], segments: [seg("coding_run"), seg("run_done", { elapsed_s: 25 * H, open: true, partial: true }), seg("total")] })} />);
    expect(steps()).toEqual(["unknown", "on", "off"]);
    expect(screen.getByTestId("ms-seg-run_done").textContent).toMatch(/active from/);
    expect(screen.getByTestId("milestones").textContent).toMatch(/request time/);
  });
  it("done, reopened and dropped", () => {
    const r = render(<MilestoneStrip m={m({ coding_at: iso(0), first_run_at: iso(1), first_run_kind: "cell", done_at: iso(5), status: "done" })} />);
    expect(steps()).toEqual(["on", "on", "on"]);
    r.unmount();
    const r2 = render(<MilestoneStrip m={m({ coding_at: iso(0), first_run_at: iso(1), first_run_kind: "cell", status: "planned" })} />);
    expect(steps()[2]).toBe("off"); // reopened: in progress again
    r2.unmount();
    render(<MilestoneStrip m={m({ coding_at: iso(0), status: "dropped" })} />);
    expect(screen.getByTestId("ms-done").textContent).toMatch(/dropped/);
    expect(screen.getByTestId("milestones").querySelector("[data-dropped=true]")).not.toBeNull();
  });
});
