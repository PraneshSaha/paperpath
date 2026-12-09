import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("./sse", () => ({ eventStream: () => ({ subscribe: () => () => undefined }) }));

import { applyRunEvent, useRun } from "./qa";

describe("streamed runs", () => {
  it("folds deltas, chips, done and errors per run, including events that arrived before mounting", () => {
    applyRunEvent({ seq: 1, type: "qa.delta", run_id: "r1", text: "Hel" });
    const { result } = renderHook(() => useRun("r1"));
    expect(result.current).toMatchObject({ text: "Hel", status: "streaming" });
    act(() => {
      applyRunEvent({ seq: 2, type: "qa.delta", run_id: "r1", text: "lo" });
      applyRunEvent({ seq: 3, type: "qa.ref", run_id: "r1", ref: { kind: "section", label: "3 Method", page: 1 } });
      applyRunEvent({ seq: 4, type: "qa.delta", run_id: "other", text: "x" });
    });
    expect(result.current?.text).toBe("Hello");
    expect(result.current?.refs).toHaveLength(1);
    act(() => applyRunEvent({ seq: 5, type: "qa.done", run_id: "r1", text: "Hello!", refs: [], model: "m", thread_id: null, cancelled: false }));
    expect(result.current).toMatchObject({ text: "Hello!", status: "done", model: "m" });

    const err = renderHook(() => useRun("r2"));
    act(() => applyRunEvent({ seq: 6, type: "qa.error", run_id: "r2", message: "Couldn't reach the AI provider." }));
    expect(err.result.current).toMatchObject({ status: "error", error: "Couldn't reach the AI provider." });
    act(() => applyRunEvent({ seq: 7, type: "qa.done", run_id: "r3", text: "", cancelled: true }));
    expect(renderHook(() => useRun("r3")).result.current?.status).toBe("cancelled");
  });
});
