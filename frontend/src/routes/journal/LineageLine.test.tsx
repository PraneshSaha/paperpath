import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Experiment } from "../../lib/journal";
import { LineageLine } from "./Experiment";

vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<typeof import("@tanstack/react-router")>()),
  Link: ({ children, params, search: _s, to: _t, ...rest }: { children: ReactNode; params?: { expId?: string }; search?: unknown; to?: string }) => (
    <a data-to={params?.expId} {...rest}>
      {children}
    </a>
  ),
}));

const e = (over: Partial<Experiment>) => ({ id: "exp-000000000001", parents: [], children: [], in_graph: false, ...over }) as unknown as Experiment;

describe("LineageLine", () => {
  it("isn't there without relatives", () => {
    const { container } = render(<LineageLine e={e({})} />);
    expect(container.textContent).toBe("");
  });
  it("names the parents with file counts, strikes a removed one, and says Forks: none yet", () => {
    render(
      <LineageLine
        e={e({
          in_graph: true,
          parents: [
            { id: "exp-a", title: "Alpha", files: 4, deleted: false },
            { id: "exp-b", title: "Beta", files: 1, deleted: true },
          ],
        } as Partial<Experiment>)}
      />,
    );
    const t = screen.getByTestId("lineage").textContent ?? "";
    expect(t).toMatch(/Forked from Alpha · 4 files/);
    expect(t).toMatch(/Beta \(removed\) · 1 file(?!s)/);
    expect(t).toMatch(/Forks: none yet/);
    expect(screen.getByText("Alpha").getAttribute("data-to")).toBe("exp-a");
    expect(screen.getByText("Beta").tagName).toBe("S");
    expect(screen.getByTestId("see-graph")).toBeTruthy();
  });
  it("lists the forks", () => {
    render(<LineageLine e={e({ in_graph: true, children: [{ id: "exp-c", title: "Gamma" }] } as Partial<Experiment>)} />);
    expect(screen.getByTestId("lineage").textContent).toMatch(/Forks: Gamma/);
  });
});
