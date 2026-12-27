import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../lib/api";
import { useToast } from "../toast";
import type { Mechanism, MechanismCard, PaperPasses, PassSpec } from "../../lib/passes";
import { ChooseMechanism, CodePill, codeGate, isFromSuggestion, MechCard, ReopenConfirm, ReplaceDialog } from "./Pass4";

const posted = vi.fn();
let chooseReply: () => unknown = () => ({ answers: {} });
vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async () => ({})),
  put: vi.fn(async () => ({})),
  post: vi.fn(async (path: string, body: unknown) => {
    posted(path, body);
    if (path.endsWith("/choose")) return chooseReply();
    return { id: "ms-1", status: "running" };
  }),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => undefined }));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, search: _s, params: _p, to: _t, ...rest }: { children: React.ReactNode; search?: unknown; params?: unknown; to?: string }) => <a {...rest}>{children}</a>,
}));
// the journal's drawer pulls in more of the app than these tests need
vi.mock("../journal/StartExperiment", () => ({ StartExperimentDrawer: () => null }));

const mech = (n: number, over: Partial<Mechanism> = {}): Mechanism => ({
  n,
  name: `Mechanism ${n}`,
  what: "Pool each region's features onto a fixed grid.",
  why: "It's the step the paper's speedup rests on.",
  from: [{ key: "p3.ablate", question: "Which ablation hurts the most?" }],
  experiment: { data: "two synthetic images", setup: "Pool a 2×2 grid by hand and compare.", hours: 2 },
  done_when: "The pooled grid matches a hand computation.",
  page0: n === 3 ? null : 2,
  quote: "we pool each region",
  ...over,
});
const sugg = (over: Partial<MechanismCard> = {}): MechanismCard => ({
  id: "ms-1",
  paper_id: 7,
  status: "done",
  error: null,
  candidates: [mech(1), mech(2), mech(3)],
  chosen_n: null,
  chosen_at: null,
  stale: false,
  paper_only: false,
  created_at: "2026-12-27T10:00:00+00:00",
  ...over,
});
const p4: PassSpec = { key: "p4", title: "Implement one core mechanism", hint: "", needs_code: true } as PassSpec;
const data = (over: Partial<PaperPasses> = {}, pass4: Partial<PaperPasses["pass4"]> = {}): PaperPasses =>
  ({
    paper_id: 7,
    title: "Fast R-CNN",
    passes: [{ key: "p1" }, { key: "p2" }, { key: "p3" }, p4, { key: "p5" }] as PassSpec[],
    path: null,
    answers: {},
    done: [1, 2, 3],
    strip: ["done", "done", "done", "open", "open"],
    pass4: { suggestion: null, experiments: [], model: { ok: true, reason: null }, code: { ok: false, at: null, how: null, experiment_id: null }, ...pass4 },
    ...over,
  }) as PaperPasses;

const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

beforeEach(() => {
  posted.mockReset();
  chooseReply = () => ({ answers: {} });
});

describe("Choose a mechanism: its states", () => {
  it("empty: offers suggestions and Write my own; the no-model state says why and links Preferences", () => {
    wrap(<ChooseMechanism data={data()} />);
    expect(screen.getByTestId("choose-empty")).toBeTruthy();
    expect((screen.getByTestId("suggest") as HTMLButtonElement).disabled).toBe(false);
  });

  it("no model: Suggest is off and the reason is shown", () => {
    wrap(<ChooseMechanism data={data({}, { model: { ok: false, reason: "No model for impl" } })} />);
    expect((screen.getByTestId("suggest") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("suggest-no-model")).toBeTruthy();
  });

  it("answers already written: quiet, nothing is suggested unasked", () => {
    wrap(<ChooseMechanism data={data({ answers: { "p4.mechanism": "my own idea" } })} />);
    expect(screen.getByTestId("choose-quiet")).toBeTruthy();
    expect(screen.queryAllByTestId("mech")).toHaveLength(0);
  });

  it("running: skeletons and a Stop", () => {
    wrap(<ChooseMechanism data={data({}, { suggestion: sugg({ status: "running", candidates: [] }) })} />);
    expect(screen.getByTestId("choose-running")).toBeTruthy();
    expect(screen.getByTestId("suggest-stop")).toBeTruthy();
  });

  it("ready: each candidate has Use this, builds-on chips, and a page only when the quote was found", () => {
    wrap(<ChooseMechanism data={data({}, { suggestion: sugg() })} />);
    expect(screen.getAllByTestId("mech")).toHaveLength(3);
    expect(screen.getAllByTestId("mech-page")).toHaveLength(2);
    expect(screen.getAllByTestId("mech-nopage")).toHaveLength(1);
    expect(screen.getAllByTestId("mech-from").length).toBeGreaterThan(0);
  });

  it("stale and paper-only notes show when the server says so", () => {
    wrap(<ChooseMechanism data={data({}, { suggestion: sugg({ stale: true, paper_only: true }) })} />);
    expect(screen.getByTestId("mech-stale")).toBeTruthy();
    expect(screen.getByText(/From the paper only/)).toBeTruthy();
  });

  it("chosen: shows the choice with Change", () => {
    wrap(<ChooseMechanism data={data({}, { suggestion: sugg({ chosen_n: 2, chosen_at: "2026-12-27T10:01:00+00:00" }) })} />);
    expect(screen.getByTestId("choose-chosen").textContent).toMatch(/Mechanism 2/);
  });

  it("failed: says so with Try again and Write my own", () => {
    wrap(<ChooseMechanism data={data({}, { suggestion: sugg({ status: "failed", error: "Too few candidates", candidates: [] }) })} />);
    expect(screen.getByTestId("choose-failed").textContent).toMatch(/Too few candidates/);
    expect(screen.getByTestId("suggest-again")).toBeTruthy();
  });

  it("Use this over different answers opens the replace dialog (the server's 409), focused on Keep mine", async () => {
    chooseReply = () => {
      throw new ApiError(409, "Replace?", { detail: { message: "Replace?", current: { "p4.mechanism": "mine", "p4.plan": "my plan" } } });
    };
    wrap(<ChooseMechanism data={data({ answers: { "p4.mechanism": "mine" } }, { suggestion: sugg() })} />);
    await waitFor(() => expect(screen.getAllByTestId("mech-use").length).toBe(3));
    fireEvent.click(screen.getAllByTestId("mech-use")[0]);
    await waitFor(() => expect(screen.getByTestId("replace-dialog")).toBeTruthy());
    expect(document.activeElement).toBe(screen.getByTestId("replace-keep"));
    expect(posted).toHaveBeenCalledWith("/mechanisms/ms-1/choose", expect.objectContaining({ n: 1 }));
  });
});

describe("the replace dialog", () => {
  it("shows both versions; Keep mine and Replace call their handlers", () => {
    const onKeep = vi.fn();
    const onReplace = vi.fn();
    render(<ReplaceDialog m={mech(1)} current={{ "p4.mechanism": "my words", "p4.plan": "my plan" }} busy={false} onKeep={onKeep} onReplace={onReplace} />);
    expect(screen.getByText(/my words/)).toBeTruthy();
    expect(screen.getByText(/Mechanism 1:/)).toBeTruthy();
    fireEvent.click(screen.getByTestId("replace-keep"));
    expect(onKeep).toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("replace-ok"));
    expect(onReplace).toHaveBeenCalled();
  });
});

describe("the Mark done gate (primary papers)", () => {
  it("locks Mark done on pass 4 until code ran, with a reason", () => {
    const g = codeGate(data(), 4);
    expect(g.locked).toBe(true);
    expect(g.reason).toBeTruthy();
    expect(codeGate(data({}, { code: { ok: true, at: "2026-12-27T10:00:00+00:00", how: "cell", experiment_id: "exp-1" } }), 4).locked).toBe(false);
  });

  it("only passes flagged needs_code are gated, and only when the server sent the code state (primary)", () => {
    expect(codeGate(data(), 3).locked).toBe(false);
    expect(codeGate(data({}, { code: undefined }), 4).locked).toBe(false);
  });

  it("a pass 4 done before M16 stays done; reopening it asks first", () => {
    const g = codeGate(data({ done: [1, 2, 3, 4] }), 4);
    expect(g.locked).toBe(false);
    expect(g.confirmReopen).toBe(true);
    const onReopen = vi.fn();
    const onCancel = vi.fn();
    render(<ReopenConfirm open onCancel={onCancel} onReopen={onReopen} />);
    expect(document.activeElement).toBe(screen.getByTestId("reopen-cancel"));
    fireEvent.click(screen.getByTestId("reopen-ok"));
    expect(onReopen).toHaveBeenCalled();
  });
});

describe("pills and hints", () => {
  it("the code pill says whether code ran", () => {
    const { rerender } = render(<CodePill code={{ ok: false, at: null, how: null }} />);
    expect(screen.getByTestId("code-none")).toBeTruthy();
    rerender(<CodePill code={{ ok: true, at: "2026-12-27T10:00:00+00:00", how: "cell" }} />);
    expect(screen.getByTestId("code-ran")).toBeTruthy();
  });

  it("an answer reads as from a suggestion only while unedited", () => {
    expect(isFromSuggestion("A:  b\n\nWhy this one: ", "A: b\n\nWhy this one: ")).toBe(true);
    expect(isFromSuggestion("A: b\n\nWhy this one: because", "A: b\n\nWhy this one: ")).toBe(false);
    expect(isFromSuggestion("", undefined)).toBe(false);
  });

  it("a builds-on chip with no answer box on the page says which answer instead", () => {
    wrap(<MechCard data={data()} m={mech(1)} picked={false} onUse={() => undefined} busy={false} />);
    fireEvent.click(screen.getByTestId("mech-from"));
    expect(useToast.getState().message).toMatch(/Which ablation hurts the most/);
  });
});
