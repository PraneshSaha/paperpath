import { describe, expect, it } from "vitest";
import { summariseRun, type Run } from "./impl";
import { usableRunners } from "../components/impl/RunnerPicker";
import { isPaid, minutes, money, runnerLabel, type Runner } from "./runners";

describe("runner helpers", () => {
  it("formats money and durations", () => {
    expect(money(null)).toBe("—");
    expect(money(0.214)).toBe("$0.21");
    expect(money(12)).toBe("$12.00");
    expect(money(0.0014)).toBe("<$0.01");
    expect(money(0)).toBe("$0.00");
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

describe("paid runners (M9a-3)", () => {
  const r = (id: string, kind: Runner["kind"], extra: Partial<Runner> = {}): Runner => ({ id, kind, name: id, is_default: false, is_archived: false, config: {}, ...extra });
  it("names Modal and RunPod by provider, others by their name", () => {
    expect(runnerLabel(r("modal", "modal"))).toBe("Modal");
    expect(runnerLabel(r("runpod", "runpod"))).toBe("RunPod");
    expect(runnerLabel(r("gpu-box", "ssh"))).toBe("gpu-box");
    expect([isPaid("modal"), isPaid("runpod"), isPaid("ssh"), isPaid(null)]).toEqual([true, true, false, false]);
  });
  it("offers a paid runner only once its key or token is saved, and never an archived one", () => {
    const list = [r("local", "local"), r("modal", "modal", { has_key: false }), r("runpod", "runpod", { has_key: true }), r("old", "ssh", { is_archived: true })];
    expect(usableRunners(list).map((x) => x.id)).toEqual(["local", "runpod"]);
    expect(usableRunners([r("modal", "modal", { has_key: true })]).map((x) => x.id)).toEqual(["modal"]);
  });
});
