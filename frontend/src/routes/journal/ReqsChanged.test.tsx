import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReqsChanged } from "./Notebook";

describe("ReqsChanged (docs/phases/M9b.md §9b.12)", () => {
  it("says requirements.txt changed and offers Stop and start", () => {
    const go = vi.fn();
    render(<ReqsChanged busy={false} onStopAndStart={go} />);
    expect(screen.getByTestId("nb-reqs-changed").textContent).toMatch(/requirements\.txt/);
    expect(screen.getByTestId("nb-reqs-changed").textContent).toMatch(/stop and start/i);
    fireEvent.click(screen.getByRole("button", { name: /stop and start/i }));
    expect(go).toHaveBeenCalledTimes(1);
  });

  it("can't be pressed while a kernel action is in flight", () => {
    const go = vi.fn();
    render(<ReqsChanged busy onStopAndStart={go} />);
    const b = screen.getByRole("button", { name: /stop and start/i });
    expect((b as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(b);
    expect(go).not.toHaveBeenCalled();
  });
});
