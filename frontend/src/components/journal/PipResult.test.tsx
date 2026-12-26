import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PipItem } from "../../lib/notebooks";
import { PipResult } from "./PipResult";

const item = (over: Partial<PipItem>): PipItem => ({ req: "x", name: "x", status: "installed", version: "1.0", loaded: null, message: "", ...over });
const done = (items: PipItem[], save = true) => ({ k: "pip" as const, running: false as const, save, items });

function show(o: Parameters<typeof PipResult>[0]["o"], { running = false, restarted = false } = {}) {
  const onRestart = vi.fn();
  render(<PipResult o={o} running={running} restarted={restarted} onRestart={onRestart} />);
  const rows = () => screen.queryAllByTestId("nb-pip");
  return { onRestart, rows };
}

describe("PipResult (docs/phases/M9b.md §9b.13)", () => {
  it("shows a spinner while the cell runs, and nothing once it doesn't", () => {
    const t = show({ k: "pip", running: true, reqs: ["opencv-python"] }, { running: true });
    expect(t.rows()[0].dataset.state).toBe("running");
    expect(t.rows()[0].textContent).toMatch(/opencv-python/);
  });
  it("hides a leftover 'installing' output", () => {
    const t = show({ k: "pip", running: true, reqs: ["opencv-python"] }, { running: false });
    expect(t.rows()).toHaveLength(0);
  });

  it("one row per package, toned by what happened", () => {
    const t = show(
      done([
        item({ name: "opencv-python", version: "4.10.0" }),
        item({ status: "already", name: "numpy", version: "2.1.3" }),
        item({ status: "stop_start", name: "sub" }),
        item({ status: "failed", message: "Nothing was installed; requirements.txt is unchanged." }),
        item({ status: "refused", message: "Removing or changing packages this way needs a fresh kernel." }),
      ]),
    );
    expect(t.rows().map((r) => [r.dataset.state, r.dataset.tone])).toEqual([
      ["installed", "good"],
      ["already", "good"],
      ["stop_start", "warn"],
      ["failed", "bad"],
      ["refused", "warn"],
    ]);
    expect(t.rows()[0].textContent).toMatch(/added to requirements\.txt/);
  });

  it("says when the line wasn't saved (--no-save)", () => {
    const t = show(done([item({})], false));
    expect(t.rows()[0].textContent).toMatch(/not saved/);
  });

  it("already loaded: Restart calls the restart op; after the Restart the new version is in use", () => {
    const o = done([item({ status: "restart", name: "numpy", version: "1.26.4", loaded: "2.1.3" })]);
    const t = show(o);
    expect(t.rows()[0].dataset.tone).toBe("warn");
    fireEvent.click(screen.getByTestId("nb-pip-restart"));
    expect(t.onRestart).toHaveBeenCalledTimes(1);
  });
  it("after a Restart the restart row is good and has no button", () => {
    const t = show(done([item({ status: "restart", name: "numpy", version: "1.26.4", loaded: "2.1.3" })]), { restarted: true });
    expect(t.rows()[0].dataset.state).toBe("restarted");
    expect(t.rows()[0].dataset.tone).toBe("good");
    expect(screen.queryByTestId("nb-pip-restart")).toBeNull();
  });
});
