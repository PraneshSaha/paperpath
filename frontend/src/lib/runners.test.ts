import { describe, expect, it } from "vitest";
import { summariseRun, type Run } from "./impl";
import { minutes, money } from "./runners";

describe("runner helpers", () => {
  it("formats money and durations", () => {
    expect(money(null)).toBe("—");
    expect(money(0.214)).toBe("$0.21");
    expect(money(12)).toBe("$12.00");
    expect(minutes(25)).toBe("25 min");
    expect(minutes(60)).toBe("1 h");
    expect(minutes(100)).toBe("1 h 40 min");
  });

  it("treats a provisioning RunPod run as in progress, with partial results not counted as a verdict", () => {
    const r: Run = { id: "run-1", workspace_id: "w", level: 3, status: "provisioning", kind: "train", result: null, created_at: "" };
    const s = summariseRun(r);
    expect(s).toMatchObject({ tone: "neutral", passed: 0, total: 0 });
    // provisioning reads differently from an ordinary running run
    expect(s?.text).not.toBe(summariseRun({ ...r, status: "running" })?.text);
  });
});
