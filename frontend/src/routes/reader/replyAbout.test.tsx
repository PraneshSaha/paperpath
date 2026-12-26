/** M14b §14.6: a reply in a pass review linked to one answer ("Replying about"), the trend, and the badges. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Composer } from "../../components/ai/composer";
import { ScoreBadge, Trend } from "../../components/path/Scorecard";
import type { PaperPasses, PassScoreCard } from "../../lib/passes";
import type { Thread } from "../../lib/qa";
import { ThreadView } from "./ask";
import { useReader } from "./store";

let thread: Thread;
const posted = vi.fn();
vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async (path: string) => {
    if (path.startsWith("/threads/")) return thread;
    if (path === "/qa/availability") return { ok: true, vision: false, model: "fake" };
    if (path.startsWith("/pass-scores/")) return card;
    return paper;
  }),
  post: vi.fn(async (path: string, body: unknown) => {
    posted(path, body);
    return { run_id: "qa-2", thread_id: "th-1" };
  }),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => undefined, eventStream: () => ({ subscribe: () => () => undefined }) }));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, search: _s, params: _p, to: _t, ...rest }: { children: React.ReactNode; search?: unknown; params?: unknown; to?: string }) => <a {...rest}>{children}</a>,
  useNavigate: () => vi.fn(),
}));

const items = [
  { n: 1, key: "p1.problem", question: "What problem are the authors solving?", answer: "Slow detectors.", removed: null },
  { n: 2, key: "p1.hypothesis", question: "What is their central hypothesis?", answer: "", removed: null },
  { n: 3, key: "p1.gone", question: "A question since removed?", answer: "x", removed: "question" as const },
];
const card: PassScoreCard = {
  id: "psc-1", paper_id: 7, pass_no: 1, path_id: null, status: "done", error: null, overall: 5, answered: 1, scored: 2, total: 2,
  title: "Understand the claim", stale: false, older_pdf: false, created_at: "2026-12-26T10:00:00+00:00", finished_at: "2026-12-26T10:00:20+00:00", trend: [],
  questions: [
    { n: 1, key: "p1.problem", question: "What problem are the authors solving?", kind: "paper", answered: true, score: 2, anchor: "partly right",
      right: [], wrong: [{ text: "The cost you describe isn't the one measured.", page: 3 }], missing: [] },
  ],
  pass_missing: [{ text: "How results change with region size." }],
};
const paper = { paper_id: 7, scores: { "1": { score_id: "psc-1", overall: 5, status: "done", stale: false } }, grader: { ok: true, reason: null }, path: null } as unknown as PaperPasses;

function show() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ThreadView id="th-1" paperId={7} onBack={() => undefined} onJumpPage={() => undefined} />
    </QueryClientProvider>,
  );
}
const box = () => screen.getByRole("textbox", { name: "Question" }) as HTMLTextAreaElement;

describe("Replying about (M14b)", () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = () => undefined;
    localStorage.clear();
    posted.mockClear();
    useReader.setState({ drafts: {}, threadRuns: {}, panel: "notes", thread: null });
    thread = {
      id: "th-1", paper_id: 7, title: "Pass 1 review", annotation_id: null, page: null, quote: null, pass_no: 1, path_id: null, pass_score_id: "psc-1",
      review_items: items, running: null,
      turns: [
        { role: "user", text: "Review my Pass 1 answers.", quote: null, image: false, about: null },
        { role: "user", text: "Not quite: it's about memory.", quote: null, image: false, about: "1" },
      ],
    };
  });

  it("I disagree links the reply and prefills it without clobbering a draft; sending carries the key and clears the link", async () => {
    useReader.getState().setDraft("th-1", "half a thought");
    show();
    const dis = await screen.findAllByTestId("score-disagree");
    fireEvent.click(dis[0]);
    const slot = await screen.findByTestId("replying-about");
    const chip = within(slot).getByTestId("answer-chip-static");
    expect(chip.tagName).not.toBe("BUTTON");
    expect(chip.closest("button")).toBeNull();
    expect(chip.textContent).toContain("What problem are the authors solving?");
    await vi.waitFor(() => expect(box().value).toMatch(/^half a thought\nAbout “The cost you describe/));
    expect(box().value).not.toMatch(/Q\d/);
    expect(box().getAttribute("aria-describedby")).toBe(slot.parentElement?.id);
    expect(useReader.getState().drafts["th-1"].about).toBe("p1.problem");

    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await vi.waitFor(() => expect(posted).toHaveBeenCalledWith("/qa/ask", expect.objectContaining({ thread_id: "th-1", about: "p1.problem" })));
    expect(screen.queryByTestId("replying-about")).toBeNull();
    expect(useReader.getState().drafts["th-1"]).toBeUndefined();
    // the pending turn shows the same chip at once (n from the thread's numbering)
    await vi.waitFor(() => expect(useReader.getState().threadRuns["th-1"]?.about).toBe("1"));
    const users = await screen.findAllByTestId("answer-chip-static");
    expect(users.length).toBeGreaterThanOrEqual(2); // the saved linked turn and the pending one
  });

  it("× unlinks the reply and gives the box focus back; a point about the whole pass links to the pass", async () => {
    show();
    const dis = await screen.findAllByTestId("score-disagree");
    fireEvent.click(dis[dis.length - 1]); // What you might be missing → the whole pass
    const slot = await screen.findByTestId("replying-about");
    expect(within(slot).getByTestId("answer-chip-static").dataset.ref).toBe("pass");
    fireEvent.click(screen.getByRole("button", { name: "Don't link this reply to an answer" }));
    expect(screen.queryByTestId("replying-about")).toBeNull();
    await vi.waitFor(() => expect(document.activeElement).toBe(box()));
    expect(box().value).toMatch(/^About “How results change/); // the text stays; only the link goes
  });

  it("a saved linked turn shows a static chip, and a link to a removed question is dropped", async () => {
    useReader.getState().setAbout("th-1", "p1.gone");
    show();
    const chips = await screen.findAllByTestId("answer-chip-static");
    expect(chips).toHaveLength(1);
    expect(chips[0].closest("[data-role=user]")?.textContent).toContain("it's about memory");
    await vi.waitFor(() => expect(useReader.getState().drafts["th-1"]).toBeUndefined());
    expect(screen.queryByTestId("replying-about")).toBeNull();
  });
});

describe("Composer prefill", () => {
  it("appends on a new line, never replacing the draft, and puts the caret at the end", async () => {
    const onDraft = vi.fn();
    const { rerender } = render(<Composer onSend={() => undefined} initial="mine" onDraft={onDraft} />);
    rerender(<Composer onSend={() => undefined} initial="mine" onDraft={onDraft} prefill={{ text: "About x: I disagree — ", nonce: 1 }} />);
    const t = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(t.value).toBe("mine\nAbout x: I disagree — ");
    expect(onDraft).toHaveBeenLastCalledWith("mine\nAbout x: I disagree — ");
    await act(() => new Promise((r) => requestAnimationFrame(() => r(undefined))));
    expect(document.activeElement).toBe(t);
    expect(t.selectionStart).toBe(t.value.length);
  });
});

describe("Trend and badges (M14b)", () => {
  it("a change in the questions breaks the line and says so; the words name every score", () => {
    const { container } = render(
      <Trend
        points={[
          { score_id: "a", overall: 4.4, created_at: "", break: false },
          { score_id: "b", overall: 5, created_at: "", break: true },
          { score_id: "c", overall: 6.9, created_at: "", break: false },
        ]}
      />,
    );
    expect(screen.getAllByTestId("trend-point").map((e) => e.textContent)).toEqual(["4.4", "5.0", "6.9"]);
    expect(screen.getAllByTestId("trend-break")).toHaveLength(1);
    expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(container.querySelectorAll("polyline")).toHaveLength(1); // 4.4 stands alone; 5.0 → 6.9 is one line
    expect(container.querySelector(".sr-only")?.textContent).toBe("Scores: 4.4, questions changed, 5.0, then 6.9");
    const one = render(<Trend points={[{ score_id: "a", overall: 4.4, created_at: "", break: false }]} />);
    expect(one.container.textContent).toBe("");
  });

  it("a badge shows the latest done number, marks stale, and says it in words", () => {
    const { rerender } = render(<ScoreBadge n={1} s={{ score_id: "s", overall: 7.5, status: "done", stale: false }} />);
    const b = screen.getByTestId("score-badge-1");
    expect(b.dataset.stale).toBe("false");
    expect(b.textContent).toContain("7.5");
    rerender(<ScoreBadge n={1} s={{ score_id: "s2", overall: 7.5, status: "running", stale: true }} />);
    expect(screen.getByTestId("score-badge-1").dataset.stale).toBe("true");
    expect(screen.getByTestId("score-badge-1").textContent).toMatch(/answers changed/);
    rerender(<ScoreBadge n={1} s={{ score_id: "s3", overall: null, status: "running", stale: false }} />);
    expect(screen.queryByTestId("score-badge-1")).toBeNull();
  });
});
