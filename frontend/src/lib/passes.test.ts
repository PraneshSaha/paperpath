import { describe, expect, it } from "vitest";
import { dimKey, passOf } from "./passes";

describe("pass answer keys", () => {
  it("a dimension's answer is a pass 2 key the server accepts", () => {
    const k = dimKey("3f2a9c1b-77aa");
    expect(passOf(k)).toBe(2);
    expect(k).toMatch(/^p[1-5]\.[a-z0-9-]{1,48}$/);
  });
  it("reads the pass number from any answer key", () => {
    for (const n of [1, 3, 4, 5]) expect(passOf(`p${n}.x`)).toBe(n);
  });
});
