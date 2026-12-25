import { describe, expect, it, vi } from "vitest";
import { ancestors, copyText, pathsFor, rowId, type Place } from "./workspace";

const exp: Place = { kind: "exp", root: "/Users/me/.paperpath/experiments/exp-0123456789ab" };
const vol: Place = { kind: "vol", root: "/Users/me/.paperpath/volumes/vol-0123456789ab/v3", env_name: "PP_VOL_KTH_WALKING", name: "kth-walking" };

describe("pathsFor (what Copy path copies)", () => {
  it("gives a file runs and remote kernels have an experiment-relative path that works everywhere", () => {
    const p = pathsFor(exp, { path: "src/model.py", in_snapshot: true });
    expect(p.macOnly).toBe(false);
    expect(p.code).toBe("src/model.py");
    expect(p.mac.startsWith(exp.root) && p.mac.endsWith("/src/model.py")).toBe(true);
  });
  it("gives a run-written or left-out file its full path, marked this-Mac-only", () => {
    const p = pathsFor(exp, { path: "runs/r-1/outputs/model.pt", in_snapshot: false });
    expect(p.macOnly).toBe(true);
    expect(p.code).toBe(p.mac);
    expect(p.code.startsWith("/")).toBe(true);
  });
  it("reads a volume file through its env var, from the server's env name, and says Modal has none", () => {
    const p = pathsFor(vol, { path: "walking/p0.avi", in_snapshot: false });
    expect(p.code).toContain('os.environ["PP_VOL_KTH_WALKING"]');
    expect(p.code).toContain("walking/p0.avi");
    expect(p.macOnly).toBe(false);
    expect(p.note).toMatch(/modal/i);
    expect(pathsFor(vol, { path: "", in_snapshot: false }).code).toBe('os.environ["PP_VOL_KTH_WALKING"]');
  });
  it("never doubles a slash", () => {
    expect(pathsFor({ kind: "exp", root: "/x/" }, { path: "a.py", in_snapshot: true }).mac).not.toContain("//");
  });
});

describe("pane helpers", () => {
  it("opens the folders that hold a file", () => {
    expect(ancestors("a/b/c.py")).toEqual(["a", "a/b"]);
    expect(ancestors("main.py")).toEqual([]);
  });
  it("keeps experiment and volume rows apart", () => {
    expect(rowId(undefined, "labels.csv")).not.toBe(rowId("vol-0123456789ab", "labels.csv"));
  });
});

describe("copyText", () => {
  it("falls back to a selection copy when the clipboard API never answers", async () => {
    vi.useFakeTimers();
    Object.defineProperty(navigator, "clipboard", { value: { writeText: () => new Promise(() => undefined) }, configurable: true });
    const exec = vi.fn(() => true);
    Object.defineProperty(document, "execCommand", { value: exec, configurable: true });
    const p = copyText("src/model.py");
    await vi.advanceTimersByTimeAsync(1600);
    expect(await p).toBe(true);
    expect(exec).toHaveBeenCalledWith("copy");
    vi.useRealTimers();
  });
});
