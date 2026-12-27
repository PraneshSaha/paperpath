import { describe, expect, it } from "vitest";
import { formatSpan } from "./speed";

describe("formatSpan (one formatter for every span, M15 §15.1.1)", () => {
  it("active time: minutes under an hour, hours with one decimal from an hour", () => {
    expect(formatSpan(59 * 60)).toMatch(/^59 min$/);
    expect(formatSpan(60 * 60)).toMatch(/^1\.0 h$/);
    expect(formatSpan(3.6 * 3600)).toMatch(/h$/);
    expect(formatSpan(28 * 60)).toMatch(/min$/);
  });
  it("elapsed: minutes under an hour, hours under a day, days with one decimal from a day", () => {
    expect(formatSpan(25 * 60, "elapsed")).toMatch(/^25 min$/);
    expect(formatSpan(3600, "elapsed")).toMatch(/^1 h$/);
    expect(formatSpan(23 * 3600, "elapsed")).toMatch(/^23 h$/);
    expect(formatSpan(24 * 3600, "elapsed")).toMatch(/^1\.0 days$/);
    expect(formatSpan(3.1 * 86400, "elapsed")).toMatch(/days$/);
  });
});
