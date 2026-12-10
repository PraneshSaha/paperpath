import { describe, expect, it } from "vitest";
import { appendLines, bytes, pickFile, summariseRun, type Run, type TestResult } from "./impl";

const t = (name: string, outcome: TestResult["outcome"]): TestResult => ({ id: `tests/t.py::${name}`, name, file: "t.py", doc: "", outcome, duration: 0.01, message: "" });
const run = (p: Partial<Run>): Run => ({ id: "run-1", workspace_id: "ws", level: 1, status: "succeeded", kind: "tests", result: null, created_at: "", ...p });

describe("summariseRun", () => {
  it("counts passing tests and says how long it took", () => {
    const s = summariseRun(run({ status: "failed", result: { tests: [t("a", "passed"), t("b", "failed")], seconds: 1.84 } }));
    expect(s).toMatchObject({ passed: 1, total: 2, tone: "bad", text: "1 / 2 passing · 1.8 s" });
  });
  it("is good only when every test passes", () => {
    expect(summariseRun(run({ result: { tests: [t("a", "passed")] } }))?.tone).toBe("good");
  });
  it("explains a run where nothing was collected", () => {
    expect(summariseRun(run({ status: "failed", result: { tests: [] } }))?.text).toMatch(/import or syntax error/);
    expect(summariseRun(run({ status: "failed", result: { tests: [], error: "Pick a dataset subset first." } }))?.text).toBe("Pick a dataset subset first.");
  });
  it("names stops, time limits and training", () => {
    expect(summariseRun(run({ status: "cancelled" }))?.text).toBe("Stopped");
    expect(summariseRun(run({ status: "timed_out", result: { tests: [], seconds: 60 } }))?.text).toBe("Stopped at the time limit · 60.0 s");
    expect(summariseRun(run({ kind: "train", status: "running" }))?.text).toBe("Training…");
    expect(summariseRun(run({ kind: "train", result: { tests: [], seconds: 3 } }))).toMatchObject({ tone: "good", text: "Training finished · 3.0 s" });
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
