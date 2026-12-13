import { describe, expect, it } from "vitest";
import { STEP_ORDER, totalScore, upsertStep, type Step, parseFromYear } from "./paths";

describe("paths helpers", () => {
  it("merges live step events in step order, replacing earlier states", () => {
    let s: Step[] = [];
    s = upsertStep(s, { step: "seeds", idx: 1, status: "running", detail: "" });
    s = upsertStep(s, { step: "intent", idx: 0, status: "ok", detail: "TopicSpec{…}" });
    s = upsertStep(s, { step: "seeds", idx: 1, status: "ok", detail: "6 seeds" });
    expect(s.map((x) => [x.step, x.status])).toEqual([["intent", "ok"], ["seeds", "ok"]]);
    expect(s[1].detail).toBe("6 seeds");
  });
  it("keeps every step once, in build order, however the events arrive", () => {
    // events for every known step, delivered in reverse and with a duplicate
    let s: Step[] = [];
    const evs = STEP_ORDER.map((step, idx) => ({ step, idx, status: "ok" as Step["status"], detail: "" })).reverse();
    for (const ev of evs) s = upsertStep(s, ev);
    s = upsertStep(s, { ...evs[3], status: "error" as Step["status"], detail: undefined as unknown as string });
    expect(s.map((x) => x.step)).toEqual(STEP_ORDER);
    expect(s.filter((x) => x.status === "error")).toHaveLength(1);
    // a missing detail is normalised, not left undefined
    expect(s.find((x) => x.status === "error")?.detail).toBe("");
  });
  it("totals a score from breakdown × weights", () => {
    const w = { relevance: 0.5, citations: 0.25, influence: 0, centrality: 0.125, coverage: 0.125 };
    expect(totalScore({ relevance: 1, citations: 0.8, centrality: 0, coverage: 0 }, w)).toBeCloseTo(0.7);
    expect(totalScore({ relevance: 1 }, null)).toBe(0);
  });
});

describe("parseFromYear", () => {
  const now = new Date("2026-12-13T12:00:00Z");
  it("treats empty as no year, and accepts whole years up to next year", () => {
    expect(parseFromYear("", now)).toEqual({ year: null });
    expect(parseFromYear("  2018 ", now)).toEqual({ year: 2018 });
    expect(parseFromYear("2027", now)).toEqual({ year: 2027 });
  });
  it.each(["1899", "2028", "18", "2018.5", "20 18", "soon", "-2018"])("refuses %s with a reason", (raw) => {
    const r = parseFromYear(raw, now);
    expect(r.year).toBeNull();
    expect(r.error).toMatch(/1900 to 2027/);
  });
});
