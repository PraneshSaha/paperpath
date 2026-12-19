import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Steps } from "../../lib/steps";
import { PrimarySteps } from "./PaperSteps";

const base = (over: Partial<Steps> = {}): Steps => ({
  paper_id: 7,
  primary: true,
  passes: { strip: ["done", "done", "started", "open", "open"], done: 2, next: 3 },
  paths: [{ path_id: "pa", title: "P", node_id: "nd", node_status: "reading", quiz: { status: "locked", quiz_id: null, score: null, best: null }, impl: { levels: [1, 2, 3], passed: [], required: true, kind: "full" } }],
  next: "passes",
  finished: false,
  can_finish: false,
  missing: ["pass 3", "pass 4", "pass 5", "the quiz", "implementation level 1"],
  reopened: false,
  ...over,
});
const step = (id: string) => document.querySelector(`[data-step="${id}"]`) as HTMLElement;

describe("PrimarySteps (M10a): passes → quiz → implement → finish", () => {
  it("highlights the current step and locks the ones after it", () => {
    render(<PrimarySteps s={base()} at="read" onStep={() => undefined} />);
    expect(screen.getByText(/Passes 2\/5/)).toBeTruthy();
    expect(step("passes").className).toContain("on");
    for (const id of ["quiz", "impl", "finish"]) expect(step(id).className).toContain("off");
  });

  it("Finish is offered only when everything is done, and the click goes to the reader's handler", () => {
    const onStep = vi.fn();
    const s = base({ passes: { strip: ["done", "done", "done", "done", "done"], done: 5, next: null }, next: "finish", can_finish: true, missing: [] });
    s.paths[0].quiz.status = "passed";
    s.paths[0].impl.passed = [1, 2, 3];
    render(<PrimarySteps s={s} at="read" onStep={onStep} />);
    expect(step("finish").className).toContain("on");
    expect(step("quiz").className).toContain("done");
    fireEvent.click(step("finish"));
    expect(onStep).toHaveBeenCalledWith("finish", expect.anything());
  });

  it("a paper with nothing to implement skips the Implement step", () => {
    const s = base();
    s.paths[0].impl = { levels: [], passed: [], required: false, kind: "none" };
    render(<PrimarySteps s={s} at="read" onStep={() => undefined} />);
    expect(step("impl")).toBeNull();
  });
});
