import { describe, expect, it } from "vitest";
import { webPlan, webStatus } from "./dataSources";

const base = { available: false, provider: "", model: "", fallback: false, routed: "", chosen: false };

describe("webPlan", () => {
  it("lets the routed provider search for itself when it can", () => {
    const w = { ...base, available: true, provider: "deepseek", model: "deepseek-flash", routed: "deepseek (deepseek-flash)" };
    expect(webPlan(w)).toEqual({
      searcher: "deepseek (deepseek-flash)",
      builder: "deepseek (deepseek-flash)",
      skipped: false,
      chosen: false,
      reason: "self",
    });
  });

  it("splits searcher and builder when the routed provider can't search", () => {
    const w = { ...base, available: true, provider: "deepseek", model: "deepseek-flash", fallback: true, routed: "deepseek-pro (deepseek-v4-pro)" };
    const p = webPlan(w);
    expect(p).toMatchObject({ searcher: "deepseek (deepseek-flash)", builder: "deepseek-pro (deepseek-v4-pro)", skipped: false, reason: "fallback" });
    expect(p.searcher).not.toBe(p.builder);
  });

  it("skips the step, with no searcher, when nobody added can search", () => {
    const w = { ...base, provider: "Ollama", model: "qwen3.5:4b", routed: "Ollama (qwen3.5:4b)" };
    expect(webPlan(w)).toEqual({ searcher: null, builder: "Ollama (qwen3.5:4b)", skipped: true, chosen: false, reason: "skipped" });
  });

  it("marks your choice as the reason, even when the routed provider can't search", () => {
    const w = { ...base, available: true, provider: "Claude", model: "claude-sonnet-5-5", fallback: true, chosen: true, routed: "deepseek (deepseek-flash)" };
    expect(webPlan(w)).toEqual({
      searcher: "Claude (claude-sonnet-5-5)",
      builder: "deepseek (deepseek-flash)",
      skipped: false,
      chosen: true,
      reason: "chosen",
    });
  });

  it("treats a chosen searcher that is also the routed provider as one provider doing both", () => {
    // no fallback means the pick is the routed provider itself (the server's label may be formatted differently)
    const w = { ...base, available: true, provider: "Claude", model: "claude-sonnet-5-5", chosen: true, routed: "Claude" };
    const p = webPlan(w);
    expect(p.reason).toBe("chosen");
    expect(p.builder).toBe(p.searcher);
    // so the sentence names one provider, not a searcher/builder split
    expect(webStatus(w).split("Claude").length - 1).toBe(1);
  });

  it("an available searcher wins over a missing routed provider, and nothing at all is 'unset', not 'skipped'", () => {
    expect(webPlan({ ...base, available: true, provider: "x", model: "m" })).toMatchObject({ reason: "self", searcher: "x (m)", builder: "x (m)" });
    expect(webPlan(base)).toEqual({ searcher: null, builder: null, skipped: false, chosen: false, reason: "unset" });
  });
});

describe("webStatus", () => {
  it("names both providers in the order they act when they differ", () => {
    const s = webStatus({ ...base, available: true, provider: "deepseek", model: "deepseek-flash", fallback: true, routed: "deepseek-pro (deepseek-v4-pro)" });
    expect(s.indexOf("deepseek-pro (deepseek-v4-pro)")).toBeGreaterThanOrEqual(0);
    expect(s.indexOf("deepseek (deepseek-flash)")).toBeGreaterThan(s.indexOf("deepseek-pro (deepseek-v4-pro)"));
  });
});
