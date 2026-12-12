import { describe, expect, it } from "vitest";
import { webStatus } from "./dataSources";

const base = { available: false, provider: "", model: "", fallback: false, routed: "", chosen: false };

describe("webStatus", () => {
  it("names the routed provider when it searches itself", () => {
    const w = { ...base, available: true, provider: "deepseek", model: "deepseek-flash", routed: "deepseek (deepseek-flash)" };
    expect(webStatus(w)).toBe("deepseek (deepseek-flash) can search the web. Your topic goes to its search; nothing else does.");
  });
  it("says which provider searches for one that can't", () => {
    const w = { ...base, available: true, provider: "deepseek", model: "deepseek-flash", fallback: true, routed: "deepseek-pro (deepseek-v4-pro)" };
    expect(webStatus(w)).toMatch(/^deepseek-pro \(deepseek-v4-pro\) builds the path but has no web search, so deepseek \(deepseek-flash\) runs the search\./);
  });
  it("says the step is skipped when no provider can search", () => {
    const w = { ...base, provider: "Ollama", model: "qwen3.5:4b", routed: "Ollama (qwen3.5:4b)" };
    expect(webStatus(w)).toMatch(/^Ollama \(qwen3\.5:4b\) has no web search, and no other provider you added has one, so this step is skipped/);
  });
  it("says it was your choice, without claiming the routed provider can't search", () => {
    const w = { ...base, available: true, provider: "Claude", model: "claude-sonnet-5-5", fallback: true, chosen: true, routed: "deepseek (deepseek-flash)" };
    expect(webStatus(w)).toBe(
      "Claude (claude-sonnet-5-5) runs the search, as you chose; deepseek (deepseek-flash) builds the path. Your topic goes to its search; nothing else does.",
    );
  });
  it("covers no provider at all", () => {
    expect(webStatus(base)).toBe("No provider is set for the path builder yet.");
  });
});
