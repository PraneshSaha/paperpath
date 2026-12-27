import { describe, expect, it } from "vitest";
import { ALL, effective, tickState, toggle, toRequest, type Rules } from "./forkTicks";

describe("fork ticks", () => {
  it("the deepest rule decides; unticking a file under a ticked folder is one exclude", () => {
    let r: Rules = ALL;
    r = toggle(r, "src/b.py", false);
    expect(effective(r, "src/a.py")).toBe(true);
    expect(effective(r, "src/b.py")).toBe(false);
    expect(tickState(r, "src", true)).toBe("some");
    expect(tickState(r, "", true)).toBe("some");
    expect(toRequest(r)).toEqual({ include: [""], exclude: ["src/b.py"] });
  });
  it("ticking a folder clears the rules under it; ticking back to the folder's state drops the rule", () => {
    let r: Rules = { "": true, "src/b.py": false, "src/c/d.py": false };
    r = toggle(r, "src", true); // "some" → on
    expect(tickState(r, "src", true)).toBe("on");
    expect(Object.keys(r).filter((k) => k.startsWith("src/"))).toEqual([]);
    r = toggle(toggle(r, "x.py", false), "x.py", false);
    expect(r).toEqual({ "": true });
  });
  it("nothing ticked is empty lists; a lone file is one include", () => {
    expect(toRequest({})).toEqual({ include: [], exclude: [] });
    const r = toggle({}, "data/one.csv", false);
    expect(toRequest(r).include).toEqual(["data/one.csv"]);
    expect(tickState(r, "data", true)).toBe("some");
    expect(tickState(r, "other", true)).toBe("off");
  });
  it("a folder named like a prefix of another isn't under it", () => {
    const r = toggle(ALL, "src", true);
    expect(effective(r, "srcx/a.py")).toBe(true);
  });
});
