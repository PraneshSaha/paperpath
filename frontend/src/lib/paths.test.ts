import { describe, expect, it } from "vitest";
import { STEP_ORDER, totalScore, upsertStep, type Step } from "./paths";

describe("paths helpers", () => {
  it("merges live step events in step order, replacing earlier states", () => {
    let s: Step[] = [];
    s = upsertStep(s, { step: "seeds", idx: 1, status: "running", detail: "" });
    s = upsertStep(s, { step: "intent", idx: 0, status: "ok", detail: "TopicSpec{…}" });
    s = upsertStep(s, { step: "seeds", idx: 1, status: "ok", detail: "6 seeds" });
    expect(s.map((x) => [x.step, x.status])).toEqual([["intent", "ok"], ["seeds", "ok"]]);
    expect(s[1].detail).toBe("6 seeds");
  });
  it("lists the eleven build steps", () => {
    expect(STEP_ORDER).toHaveLength(11);
    expect(STEP_ORDER[1]).toBe("web");
    expect(STEP_ORDER[0]).toBe("intent");
    expect(STEP_ORDER.at(-1)).toBe("done");
  });
  it("totals a score from breakdown × weights", () => {
    const w = { relevance: 0.5, citations: 0.25, influence: 0, centrality: 0.125, coverage: 0.125 };
    expect(totalScore({ relevance: 1, citations: 0.8, centrality: 0, coverage: 0 }, w)).toBeCloseTo(0.7);
    expect(totalScore({ relevance: 1 }, null)).toBe(0);
  });
});
