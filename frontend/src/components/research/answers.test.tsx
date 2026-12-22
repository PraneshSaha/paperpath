import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { authorsShort, shortTitle } from "../../lib/answers";
import { findings } from "../../lib/passes";
import { FindingForm } from "./FindingForm";

vi.mock("../../lib/passes", async (orig) => ({ ...(await orig<typeof import("../../lib/passes")>()), findings: { create: vi.fn(), draft: vi.fn() } }));

const wrap = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

describe("answers helpers", () => {
  it("shortens authors and titles", () => {
    expect(authorsShort({ authors: ["A", "B"], n_authors: 5 })).toMatch(/et al/);
    expect(authorsShort({ authors: ["A"], n_authors: 1 })).not.toMatch(/et al/);
    expect(shortTitle("GridPool: Regional pooling for detectors")).toBe("GridPool");
    const long = "A very long title without any colon in it that goes on and on and on";
    expect(shortTitle(long).length).toBeLessThan(long.length);
  });
});

describe("FindingForm's Paper field (Record answer, M12)", () => {
  beforeEach(() => vi.mocked(findings.create).mockResolvedValue({ ids: ["f-1"] }));
  const q = { id: "ri-1", text: "Does the grid help at high resolution?" };

  it("starts with the paper cited and the answers box ticked, and saves both", async () => {
    const user = userEvent.setup();
    const saved = vi.fn();
    wrap(<FindingForm target={{ candidates: [q], itemIds: [q.id], paper: { id: 7, title: "Region pooling at higher input resolution" }, answers: true }} onDone={() => {}} onSaved={saved} />);
    expect(screen.getByTestId("finding-paper")).toHaveTextContent("Region pooling");
    expect(screen.getByTestId("finding-answers")).toBeChecked();
    await user.click(screen.getByRole("button", { name: "supported" }));
    await user.type(screen.getByLabelText("Your words"), "It still helps above 1000px.");
    await user.click(screen.getByTestId("save-finding"));
    expect(findings.create).toHaveBeenCalledWith(expect.objectContaining({ item_ids: [q.id], paper_id: 7, answers: true, verdict: "supported" }));
    expect(saved).toHaveBeenCalled();
  });

  it("can drop the cited paper", async () => {
    const user = userEvent.setup();
    wrap(<FindingForm target={{ candidates: [q], itemIds: [q.id], paper: { id: 7, title: "P" } }} onDone={() => {}} />);
    await user.click(screen.getByRole("button", { name: "Don't cite this paper" }));
    expect(screen.getByTestId("cite-paper")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "refuted" }));
    await user.type(screen.getByLabelText("Your words"), "No.");
    await user.click(screen.getByTestId("save-finding"));
    expect(findings.create).toHaveBeenLastCalledWith(expect.objectContaining({ paper_id: null, answers: false }));
  });
});
