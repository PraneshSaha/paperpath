import { describe, expect, it } from "vitest";
import type { PassDot } from "../../lib/passes";
import { firstOpenPass, isPassLocked, shownPass } from "./passOrder";

const strip = (done: number[], started: number[] = []): PassDot[] => [1, 2, 3, 4, 5].map((n) => (done.includes(n) ? "done" : started.includes(n) ? "started" : "open"));

describe("pass order (the reader accordion and the wide view share it)", () => {
  it("on a primary paper, passes after the first not-done one are locked", () => {
    const s = strip([1], [3]);
    expect(firstOpenPass(s)).toBe(2);
    expect([1, 2, 3, 4, 5].map((n) => isPassLocked(s, n, true))).toEqual([false, false, true, true, true]);
  });

  it("a pass done out of order doesn't open the ones after the gap", () => {
    expect(isPassLocked(strip([1, 3]), 3, true)).toBe(true);
    expect(isPassLocked(strip([1, 3]), 2, true)).toBe(false);
  });

  it("not primary: nothing locks", () => {
    expect([1, 2, 3, 4, 5].some((n) => isPassLocked(strip([]), n, false))).toBe(false);
  });

  it("shows the asked-for pass when it's open, else the first not done, and pass 5 once all are done", () => {
    expect(shownPass(strip([1, 2]), true, 2)).toBe(2);
    expect(shownPass(strip([1]), true, 5)).toBe(2); // locked: falls back
    expect(shownPass(strip([1]), false, 5)).toBe(5); // not primary: any pass
    expect(shownPass(strip([1, 2, 3]), true)).toBe(4);
    expect(shownPass(strip([1, 2, 3, 4, 5]), true)).toBe(5);
    expect(shownPass(strip([1, 2, 3, 4, 5]), true, 3)).toBe(3);
    expect(shownPass(strip([]), true, 9)).toBe(1);
  });
});
