import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Steps } from "../../lib/steps";
import { PrimarySteps } from "./PaperSteps";
import { ReproduceChip } from "./Reproduce";

const base = (over: Partial<Steps> = {}): Steps => ({
  paper_id: 7,
  primary: true,
  passes: { strip: ["done", "done", "started", "open", "open"], done: 2, next: 3 },
  paths: [{ path_id: "pa", title: "P", node_id: "nd", node_status: "reading", quiz: { status: "locked", quiz_id: null, score: null, best: null } }],
  next: "passes",
  finished: false,
  can_finish: false,
  missing: ["pass 3", "pass 4", "pass 5", "the quiz"],
  reopened: false,
  reproduce: { status: "none", experiments: 0, guided: [], current: null },
  ...over,
});
const step = (id: string) => document.querySelector(`[data-step="${id}"]`) as HTMLElement;

describe("PrimarySteps (M10a, M16): passes → quiz → finish", () => {
  it("highlights the current step and locks the ones after it", () => {
    render(<PrimarySteps s={base()} at="read" onStep={() => undefined} />);
    expect(screen.getByText(/Passes 2\/5/)).toBeTruthy();
    expect(step("passes").className).toContain("on");
    for (const id of ["quiz", "finish"]) expect(step(id).className).toContain("off");
  });

  it("has no Implement step, whatever the paper's implementability", () => {
    render(<PrimarySteps s={base()} at="read" onStep={() => undefined} />);
    const ids = [...document.querySelectorAll("[data-step]")].map((e) => e.getAttribute("data-step"));
    expect(ids).toEqual(["passes", "quiz", "finish"]);
    expect(screen.queryByText(/Implement/)).toBeNull();
  });

  it("Finish follows the quiz, and the click goes to the reader's handler", () => {
    const onStep = vi.fn();
    const s = base({ passes: { strip: ["done", "done", "done", "done", "done"], done: 5, next: null }, next: "finish", can_finish: true, missing: [] });
    s.paths[0].quiz.status = "passed";
    render(<PrimarySteps s={s} at="read" onStep={onStep} />);
    expect(step("finish").className).toContain("on");
    expect(step("quiz").className).toContain("done");
    fireEvent.click(step("finish"));
    expect(onStep).toHaveBeenCalledWith("finish", expect.anything());
  });

  it("the Reproduce chip is never inside the step sequence", () => {
    render(
      <span>
        <PrimarySteps s={base()} at="read" onStep={() => undefined} />
        <ReproduceChip status="active" paperId={7} onClick={() => undefined} />
      </span>,
    );
    const nav = screen.getByTestId("primary-steps");
    const chip = screen.getByTestId("reproduce-chip");
    expect(nav.contains(chip)).toBe(false);
    expect(chip.textContent).toMatch(/Reproduce/);
    expect(chip.getAttribute("data-s")).toBe("active");
  });
});
