import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Path, PathNode } from "../../lib/paths";

vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<typeof import("@tanstack/react-router")>()),
  Link: ({ children, search, params, to, ...rest }: { children: ReactNode; search?: Record<string, string>; params?: Record<string, string>; to?: string }) => {
    const href = (to ?? "").replace("$pathId", params?.pathId ?? "") + (search ? `?${new URLSearchParams(search)}` : "");
    return (
      <a href={href} {...rest}>
        {children}
      </a>
    );
  },
  useNavigate: () => vi.fn(),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => {} }));
vi.mock("../../components/path/Onward", () => ({ BuiltOn: () => null, TowardQuestionDrawer: () => null }));
const gate: { reason: string | null } = { reason: null };
vi.mock("../../lib/paths", async (orig) => ({ ...(await orig<typeof import("../../lib/paths")>()), useBuilderGate: () => gate.reason }));

const { ExtendMenu, Lineage } = await import("./Path");

const node = (id: string, paper_id: number, title: string, primary = "none") => ({ id, paper_id, title, year: 2000 + paper_id, primary }) as unknown as PathNode;
const base = {
  id: "pa", title: "JEPA and its variants", status: "active", stages: [], concepts: [], children: [], parents: [], combined_into: [], question: null, parent: null, extension_kind: null, expansion: null,
  nodes: [node("n1", 1, "CPC"), node("n2", 2, "SimCLR", "primary"), node("n3", 3, "BYOL"), node("n4", 4, "I-JEPA", "primary")],
} as unknown as Path; // fmt: skip

function show(ui: ReactNode) {
  return render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);
}

describe("ExtendMenu (M18 §18.2.1)", () => {
  it("From one paper… lists primary papers first, each group in path order, and a pick hands over the node", () => {
    gate.reason = null;
    const onPaper = vi.fn();
    show(<ExtendMenu p={base} onPaper={onPaper} />);
    fireEvent.click(screen.getByTestId("extend"));
    const items = screen.getAllByRole("menuitem");
    fireEvent.click(items.find((b) => /one paper/i.test(b.textContent ?? "")) as HTMLElement);
    const picks = within(screen.getByTestId("extend-pick")).getAllByRole("button");
    expect(picks.map((b) => b.getAttribute("data-testid"))).toEqual(["pick-paper-2", "pick-paper-4", "pick-paper-1", "pick-paper-3"]);
    fireEvent.click(screen.getByTestId("pick-paper-3"));
    expect(onPaper).toHaveBeenCalledWith(expect.objectContaining({ id: "n3" }));
  });

  it("the gate disables the whole menu trigger, with the reason", () => {
    gate.reason = "The path builder needs an AI model. No provider is set up.";
    show(<ExtendMenu p={base} onPaper={() => undefined} />);
    const trigger = screen.getByTestId("extend") as HTMLButtonElement;
    expect(trigger.disabled).toBe(true);
    expect(trigger.title).toBe(gate.reason);
    gate.reason = null;
  });
});

describe("Lineage, expand variant (M18 §18.2.10)", () => {
  const seed = { paper_id: 1, title: "CPC", year: 2018 };
  const child = (over: Partial<Path>) => ({ ...base, id: "pc", parent: { id: "pa", title: "JEPA and its variants", status: "active" }, extension_kind: "expand", expansion: { seed, direction: "robotic grasping", topic: null, parent_node_id: "n1" }, ...over }) as unknown as Path;

  it("links the seed to its node on the parent", () => {
    show(<Lineage p={child({})} />);
    expect(screen.getByTestId("expanded-from-seed").getAttribute("href")).toBe("/paths/pa?node=n1");
    expect(screen.getByTestId("expanded-from-parent").getAttribute("href")).toBe("/paths/pa");
  });

  it("a deleted parent and a removed seed are said so, not linked", () => {
    const { unmount } = show(<Lineage p={child({ parent: null, expansion: { seed, direction: "x", topic: null, parent_node_id: null } })} />);
    expect(screen.getByTestId("expanded-from-seed").getAttribute("href")).toBeNull();
    expect(screen.getByTestId("expanded-from-parent-gone")).toBeTruthy();
    unmount();
    show(<Lineage p={child({ expansion: { seed: null, direction: "x", topic: null, parent_node_id: null } })} />);
    expect(screen.getByTestId("expanded-from-removed")).toBeTruthy();
    expect(screen.queryByTestId("expanded-from-seed")).toBeNull();
  });
});
