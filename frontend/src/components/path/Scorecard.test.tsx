import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperPasses, PassScoreCard } from "../../lib/passes";
import { Scorecard } from "./Scorecard";

// the API under lib/passes: GET passes → `paperData`, GET a score → `cardData`, POST a score → psc-2
let paperData: PaperPasses;
let cardData: PassScoreCard;
const posted = vi.fn();
vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async (path: string) => (path.startsWith("/pass-scores/") ? cardData : paperData)),
  post: vi.fn(async (path: string, body: unknown) => {
    posted(path, body);
    return { score_id: "psc-2", reused: false };
  }),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => undefined }));
// page chips are router links: a plain anchor with the same href is enough here
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, search, params: _p, to: _t, ...rest }: { children: React.ReactNode; search?: { page?: number }; params?: unknown; to?: string }) => (
    <a href={`/read/7?page=${search?.page ?? ""}`} {...rest}>
      {children}
    </a>
  ),
}));

const card = (over: Partial<PassScoreCard> = {}): PassScoreCard => ({
  id: "psc-1",
  paper_id: 7,
  pass_no: 1,
  path_id: null,
  status: "done",
  error: null,
  overall: 5,
  answered: 3,
  scored: 4,
  total: 4,
  title: "Understand the claim",
  questions: [
    { n: 1, key: "p1.problem", question: "What problem are the authors solving?", kind: "paper", answered: true, score: 3, anchor: "right, with a gap",
      right: [{ text: "Names the per-region cost.", page: 1, span: "ran the backbone once per region" }], wrong: [], missing: [{ text: "What it compares against.", page: 3 }] },
    { n: 2, key: "p1.hypothesis", question: "What is their central hypothesis?", kind: "paper", answered: true, score: 2, anchor: "partly right",
      right: [{ text: "Made-up quote, no page." }], wrong: [{ text: "Not their claim.", page: 3 }], missing: [] },
  ],
  pass_missing: [{ text: "The scale prior." }],
  stale: false,
  older_pdf: false,
  created_at: "2026-12-25T10:00:00+00:00",
  finished_at: "2026-12-25T10:00:20+00:00",
  trend: [],
  ...over,
});
const paper = (over: Partial<PaperPasses> = {}) =>
  ({ paper_id: 7, scores: { "1": { score_id: "psc-1", overall: 5, status: "done", stale: false } }, grader: { ok: true, reason: null }, path: null, ...over }) as PaperPasses;

function show(startedFrom: string | null = "psc-1") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Scorecard paperId={7} passNo={1} pathId={null} startedFrom={startedFrom} />
    </QueryClientProvider>,
  );
}

describe("Scorecard (M14 §14.1.5)", () => {
  beforeEach(() => {
    localStorage.clear();
    paperData = paper();
    cardData = card();
  });

  it("shows the pass out of 10, a block per question, and verified pages only; Score again is off while current", async () => {
    show();
    expect((await screen.findByTestId("score-overall")).textContent).toBe("5.0 / 10");
    expect(screen.getAllByTestId("score-question")).toHaveLength(2);
    const pages = screen.getAllByTestId("score-page");
    expect(pages[0].textContent).toBe("p. 2"); // stored 0-based (page 1) → read as p. 2
    expect(pages[0].closest("a")?.getAttribute("href")).toMatch(/[?&]page=2(&|$)/); // the reader's page is 1-based
    expect(pages[0].getAttribute("title")).toContain("ran the backbone once per region");
    expect(screen.getByText("no page")).toBeTruthy();
    expect(screen.getByText("What you might be missing")).toBeTruthy();
    const again = screen.getByTestId("score-again") as HTMLButtonElement;
    expect(again.disabled).toBe(true);
    expect(again.title).toMatch(/haven't changed/);
  });

  it("stale: says so and Score again is on; it asks for a new score", async () => {
    paperData = paper({ scores: { "1": { score_id: "psc-1", overall: 5, status: "done", stale: true } } });
    show();
    expect(await screen.findByTestId("score-stale")).toBeTruthy();
    const again = screen.getByTestId("score-again") as HTMLButtonElement;
    expect(again.disabled).toBe(false);
    fireEvent.click(again);
    await vi.waitFor(() => expect(posted).toHaveBeenCalledWith("/papers/7/passes/scores", { pass_no: 1, path_id: null }));
  });

  it("expanded the first time, collapsed on a later visit", async () => {
    cardData = card({ id: "psc-new" });
    paperData = paper({ scores: { "1": { score_id: "psc-new", overall: 5, status: "done", stale: false } } });
    const first = show("psc-new");
    expect(await screen.findAllByTestId("score-question")).toHaveLength(2);
    first.unmount();
    // a later page load reads the stored mark (the in-memory set only keeps it open within this page)
    expect(localStorage.getItem("pp-score-seen:psc-new")).toBe("1");
  });

  it("running, failed and no-grader states say what's happening", async () => {
    cardData = card({ id: "psc-r", status: "running", overall: null });
    paperData = paper({ scores: { "1": { score_id: "psc-r", overall: null, status: "running", stale: false } } });
    const a = show();
    expect((await screen.findByTestId("scorecard")).dataset.state).toBe("running");
    expect(screen.getByText("Scoring your answers…")).toBeTruthy();
    a.unmount();

    cardData = card({ id: "psc-f", status: "failed", overall: null, error: "Scoring took longer than two minutes." });
    paperData = paper({ scores: { "1": { score_id: "psc-f", overall: null, status: "failed", stale: false } } });
    const b = show();
    expect(await screen.findByText(/longer than two minutes/)).toBeTruthy();
    expect((screen.getByTestId("score-retry") as HTMLButtonElement).disabled).toBe(false);
    b.unmount();

    paperData = paper({ scores: {}, grader: { ok: false, reason: "no grader" } });
    show(null);
    expect((await screen.findByTestId("scorecard")).dataset.state).toBe("no-grader");
    expect(screen.getByText(/needs a grader model/)).toBeTruthy();
  });
});
