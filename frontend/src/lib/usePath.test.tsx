import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

type Handler = (ev: Record<string, unknown>) => void;
const handlers: { fn: Handler; types: readonly string[] }[] = [];
vi.mock("./sse", () => ({ useSSE: (fn: Handler, types: readonly string[]) => void handlers.push({ fn, types }) }));

const get = vi.fn();
vi.mock("./api", async (orig) => ({ ...(await orig<typeof import("./api")>()), get: (url: string) => get(url) }));

const { usePath } = await import("./paths");

function emit(ev: Record<string, unknown>) {
  for (const h of handlers) if (h.types.includes(String(ev.type))) h.fn(ev);
}

describe("usePath (M18 §18.2.10)", () => {
  it("refetches the parent on a child's path.status, not on the child's path.changed", async () => {
    get.mockResolvedValue({ id: "pa", status: "active", steps: [], children: [{ id: "path-child", title: "x", status: "building" }] });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => usePath("pa"), { wrapper });
    await waitFor(() => expect(result.current.data).toBeTruthy());
    const before = get.mock.calls.length;
    emit({ type: "path.changed", path_id: "path-child" });
    emit({ type: "path.status", path_id: "path-other" });
    await new Promise((r) => setTimeout(r, 20));
    expect(get.mock.calls.length).toBe(before);
    emit({ type: "path.status", path_id: "path-child" });
    await waitFor(() => expect(get.mock.calls.length).toBe(before + 1));
  });
});
