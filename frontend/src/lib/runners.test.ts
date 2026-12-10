import { describe, expect, it } from "vitest";
import { summariseRun, type Run } from "./impl";
import { minutes, money, runnerLabel } from "./runners";

describe("runner helpers", () => {
  it("formats money and durations", () => {
    expect(money(null)).toBe("—");
    expect(money(0.214)).toBe("$0.21");
    expect(money(12)).toBe("$12.00");
    expect(minutes(25)).toBe("25 min");
    expect(minutes(60)).toBe("1 h");
    expect(minutes(100)).toBe("1 h 40 min");
  });

  it("labels runners by kind", () => {
    expect(runnerLabel({ kind: "local", name: "This machine" })).toBe("Local");
    expect(runnerLabel({ kind: "runpod", name: "runpod" })).toBe("RunPod");
    expect(runnerLabel({ kind: "ssh", name: "gpu-box" })).toBe("gpu-box");
  });

  it("says a RunPod run is starting while the pod is provisioned", () => {
    const r: Run = { id: "run-1", workspace_id: "w", level: 3, status: "provisioning", kind: "train", result: null, created_at: "" };
    expect(summariseRun(r)?.text).toBe("Starting the pod…");
  });
});
