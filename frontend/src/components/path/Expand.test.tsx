import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../lib/api";
import type { ExpandPreview, ExpandSuggestions, Path, PathNode } from "../../lib/paths";

vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<typeof import("@tanstack/react-router")>()),
  Link: ({ children, search: _s, params: _p, to: _t, ...rest }: { children: ReactNode; search?: unknown; params?: unknown; to?: string }) => <a {...rest}>{children}</a>,
  useNavigate: () => vi.fn(),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => {} }));

const api = {
  suggestions: undefined as Promise<ExpandSuggestions> | undefined,
  preview: vi.fn<(id: string, body: unknown, signal?: AbortSignal) => Promise<ExpandPreview>>(),
  expand: vi.fn<(id: string, body: unknown) => Promise<{ id: string; job_id: string; title: string; checked: boolean }>>(),
};
vi.mock("../../lib/paths", async (orig) => {
  const m = await orig<typeof import("../../lib/paths")>();
  return {
    ...m,
    paths: {
      ...m.paths,
      expandContext: () => Promise.resolve({ read_total: 7, parent_total: 21, depth: "deep", parent_title: "JEPA and its variants", seed_short: "CPC" }),
      expandSuggestions: () => api.suggestions,
      expandPreview: (id: string, body: unknown, signal?: AbortSignal) => api.preview(id, body, signal),
      expand: (id: string, body: unknown) => api.expand(id, body),
    },
  };
});

const { ExpandDrawer, ExpandedChip, expandedLabel } = await import("./Expand");

const node = { id: "n1", paper_id: 11, title: "Representation Learning with Contrastive Predictive Coding", year: 2018 } as unknown as PathNode;
const path = { id: "pa", title: "JEPA and its variants", status: "active", nodes: [node] } as unknown as Path;
const preview = (over: Partial<ExpandPreview> = {}): ExpandPreview => ({ checked: true, new: 9, read: 1, on_parent: 0, complete: false, short: false, ...over });
const ok: ExpandSuggestions = { state: "ok", citing_total: 120, topics: [{ id: "T9201", name: "Robotic Grasping", count: 38 }, { id: "T9202", name: "Medical Image Analysis", count: 12 }] };

function show() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ExpandDrawer p={path} node={node} onClose={() => undefined} />
    </QueryClientProvider>,
  );
}
const type = (t: string) => fireEvent.change(screen.getByTestId("expand-direction"), { target: { value: t } });
const build = () => screen.getByTestId("expand-build") as HTMLButtonElement;

beforeEach(() => {
  api.suggestions = Promise.resolve(ok);
  api.preview.mockReset().mockResolvedValue(preview());
  api.expand.mockReset().mockResolvedValue({ id: "path-c", job_id: "j", title: "CPC → x", checked: true });
});

describe("ExpandDrawer (M18 §18.2.2)", () => {
  it("Build path waits only for a valid direction, not for suggestions or the preview", async () => {
    api.suggestions = new Promise(() => undefined); // never answers
    api.preview.mockReturnValue(new Promise(() => undefined));
    show();
    expect(screen.getByTestId("expand-suggestions").getAttribute("data-state")).toBe("loading");
    expect(screen.getAllByTestId("skeleton-row").length).toBeGreaterThan(0);
    type("ro");
    expect(build().disabled).toBe(true);
    type("robotic grasping");
    expect(build().disabled).toBe(false);
    // the totals line comes from the database read, before any suggestion
    await waitFor(() => expect(screen.getByTestId("expand-totals")).toBeTruthy());
  });

  it("a suggestion sends its topic id, and editing the text drops it", async () => {
    show();
    fireEvent.click(await screen.findByTestId("expand-topic-T9201"));
    expect((screen.getByTestId("expand-direction") as HTMLInputElement).value).toBe("Robotic Grasping");
    expect(screen.getByTestId("expand-topic-T9201").getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(build());
    await waitFor(() => expect(api.expand).toHaveBeenCalled());
    expect(api.expand.mock.calls[0][1]).toMatchObject({ paper_id: 11, topic_id: "T9201" });
    type("Robotic Grasping arms");
    expect(screen.getByTestId("expand-topic-T9201").getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(build());
    await waitFor(() => expect(api.expand).toHaveBeenCalledTimes(2));
    expect(api.expand.mock.calls[1][1]).not.toHaveProperty("topic_id");
  });

  it("the preview's callouts: few warns, nothing disables Build path", async () => {
    api.preview.mockResolvedValue(preview({ new: 3, complete: true, short: true }));
    const { unmount } = show();
    type("lesion detection");
    await waitFor(() => expect(screen.getByTestId("expand-few")).toBeTruthy(), { timeout: 2000 });
    expect(screen.getByTestId("expand-found").getAttribute("data-new")).toBe("3");
    expect(build().disabled).toBe(false);
    unmount();
    api.preview.mockResolvedValue(preview({ new: 0, complete: true, short: true }));
    show();
    type("protein folding");
    await waitFor(() => expect(screen.getByTestId("expand-nothing")).toBeTruthy(), { timeout: 2000 });
    expect(screen.queryByTestId("expand-few")).toBeNull();
    expect(build().disabled).toBe(true);
  });

  it("a newer keystroke aborts the older preview", async () => {
    const signals: AbortSignal[] = [];
    api.preview.mockImplementation((_i, _b, signal) => {
      if (signal) signals.push(signal);
      return new Promise(() => undefined);
    });
    show();
    type("robotic");
    await waitFor(() => expect(signals).toHaveLength(1), { timeout: 2000 });
    type("robotic grasping");
    expect(signals[0].aborted).toBe(true);
    await waitFor(() => expect(signals).toHaveLength(2), { timeout: 2000 });
    expect(signals[1].aborted).toBe(false);
  });

  it("a 409 shows expand-error and keeps the drawer and the text", async () => {
    api.expand.mockRejectedValue(new ApiError(409, "There's already a path from this paper toward that.", { reason: "none" }));
    show();
    type("robotic grasping");
    fireEvent.click(build());
    expect(await screen.findByTestId("expand-error")).toBeTruthy();
    expect(screen.getByTestId("expand-drawer")).toBeTruthy();
    expect((screen.getByTestId("expand-direction") as HTMLInputElement).value).toBe("robotic grasping");
  });

  it("no citing papers: the sentence, and Build path disabled", async () => {
    api.suggestions = Promise.resolve({ state: "none", citing_total: 0, topics: [] });
    show();
    type("robotic grasping");
    await screen.findByTestId("expand-no-lineage");
    expect(build().disabled).toBe(true);
  });

  it("a Semantic Scholar path shows no suggestions", async () => {
    api.suggestions = Promise.resolve({ state: "s2", citing_total: 0, topics: [] });
    show();
    await waitFor(() => expect(screen.queryByTestId("expand-suggestions")).toBeNull());
  });
});

describe("expandedLabel and ExpandedChip", () => {
  it("singular for one, plural otherwise, and the chip carries the count", () => {
    expect(expandedLabel(1)).toMatch(/path$/);
    expect(expandedLabel(2)).toMatch(/paths$/);
    expect(expandedLabel(1).replace(/1/, "2")).not.toBe(expandedLabel(2));
    const { container, rerender } = render(<ExpandedChip n={2} />);
    expect(container.querySelector("[data-testid=expanded-chip]")?.getAttribute("data-count")).toBe("2");
    rerender(<ExpandedChip n={0} />);
    expect(container.querySelector("[data-testid=expanded-chip]")).toBeNull();
  });
});
