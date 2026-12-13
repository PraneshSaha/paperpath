import { describe, expect, it } from "vitest";
import { appendLines, bytes, pickFile, summariseRun, type Run, type TestResult } from "./impl";

const t = (name: string, outcome: TestResult["outcome"]): TestResult => ({ id: `tests/t.py::${name}`, name, file: "t.py", doc: "", outcome, duration: 0.01, message: "" });
const run = (p: Partial<Run>): Run => ({ id: "run-1", workspace_id: "ws", level: 1, status: "succeeded", kind: "tests", result: null, created_at: "", ...p });

describe("summariseRun", () => {
  it("counts passing tests and says how long it took", () => {
    const s = summariseRun(run({ status: "failed", result: { tests: [t("a", "passed"), t("b", "failed")], seconds: 1.84 } }));
    expect(s).toMatchObject({ passed: 1, total: 2, tone: "bad" });
    expect(s?.text).toMatch(/\b1 \/ 2\b/);
    expect(s?.text).toMatch(/1\.8 s/);
  });
  it("is good only when every test passes; skipped and errored tests don't count as passing", () => {
    expect(summariseRun(run({ result: { tests: [t("a", "passed"), t("b", "passed")] } }))).toMatchObject({ passed: 2, total: 2, tone: "good" });
    expect(summariseRun(run({ result: { tests: [t("a", "passed"), t("b", "skipped"), t("c", "error")] } }))).toMatchObject({ passed: 1, total: 3, tone: "bad" });
    // no seconds -> no duration suffix
    expect(summariseRun(run({ result: { tests: [t("a", "passed")] } }))?.text).not.toMatch(/ s$/);
  });
  it("a run where nothing was collected is bad with zero totals, and surfaces the server's error verbatim", () => {
    const empty = summariseRun(run({ status: "failed", result: { tests: [] } }));
    expect(empty).toMatchObject({ passed: 0, total: 0, tone: "bad" });
    expect(empty?.text).toMatch(/import or syntax error/);
    // the error is what the user must act on, so it is shown as is
    expect(summariseRun(run({ status: "failed", result: { tests: [], error: "Pick a dataset subset first." } }))?.text).toBe("Pick a dataset subset first.");
  });
  it("tones stops, time limits and training by outcome", () => {
    expect(summariseRun(run({ status: "cancelled" }))?.tone).toBe("warn");
    const timedOut = summariseRun(run({ status: "timed_out", result: { tests: [t("a", "passed")], seconds: 60 } }));
    expect(timedOut).toMatchObject({ tone: "bad", passed: 1, total: 1 });
    expect(timedOut?.text).toMatch(/60\.0 s/);
    expect(summariseRun(run({ kind: "train", status: "running" }))?.tone).toBe("neutral");
    expect(summariseRun(run({ kind: "tests", status: "queued" }))?.tone).toBe("neutral");
    expect(summariseRun(run({ kind: "train", result: { tests: [], seconds: 3 } }))).toMatchObject({ tone: "good", total: 0 });
    expect(summariseRun(run({ kind: "train", status: "failed", result: { tests: [t("a", "passed")] } }))).toMatchObject({ tone: "bad", total: 0 });
    // running train vs tests read differently
    expect(summariseRun(run({ kind: "train", status: "running" }))?.text).not.toBe(summariseRun(run({ kind: "tests", status: "running" }))?.text);
    expect(summariseRun(null)).toBeNull();
  });
});

describe("file tabs and the console", () => {
  const files = [{ path: "ops.py", content: "" }, { path: "roi.py", content: "" }];
  it("keeps the open tab when it still exists, else the first file", () => {
    expect(pickFile(files, "roi.py")).toBe("roi.py");
    expect(pickFile(files, "gone.py")).toBe("ops.py");
    expect(pickFile(files, null)).toBe("ops.py");
    expect(pickFile([], "x")).toBeNull();
  });
  it("keeps only the newest console lines", () => {
    expect(appendLines(["a", "b"], ["c"], 2)).toEqual(["b", "c"]);
    expect(appendLines([], ["x"])).toEqual(["x"]);
  });
  it("formats sizes", () => {
    expect(bytes(12_000_000)).toBe("12 MB");
    expect(bytes(2_000_000_000)).toBe("2.0 GB");
    expect(bytes(19_000_000_000)).toBe("19 GB");
    expect(bytes(400)).toBe("1 KB");
    expect(bytes(null)).toBe("unknown");
    expect(bytes(0)).toBe("0 MB");
  });
});
