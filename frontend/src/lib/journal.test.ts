import { describe, expect, it } from "vitest";
import { byDay, dayLabel, duration, limitLabel } from "./journal";

const NOW = new Date(2026, 11, 18, 15, 0);
const at = (d: number, h = 10) => new Date(2026, 11, d, h).toISOString();

describe("journal days", () => {
  it("names today, yesterday, then dates (with the year only when it differs)", () => {
    expect(dayLabel(at(18, 1), NOW)).toBe("Today");
    expect(dayLabel(at(17, 23), NOW)).toBe("Yesterday");
    expect(dayLabel(at(12), NOW)).not.toMatch(/2026/);
    expect(dayLabel(new Date(2025, 11, 12).toISOString(), NOW)).toMatch(/2025/);
  });
  it("groups consecutive entries by day, keeping their order", () => {
    const xs = [{ created_at: at(18, 12), n: 1 }, { created_at: at(18, 9), n: 2 }, { created_at: at(17), n: 3 }, { created_at: at(12), n: 4 }];
    const g = byDay(xs, NOW);
    expect(g.map((x) => x.day).slice(0, 2)).toEqual(["Today", "Yesterday"]);
    expect(g.map((x) => x.items.map((i) => i.n))).toEqual([[1, 2], [3], [4]]);
  });
});

describe("durations and limits", () => {
  it("reads like a person would say it", () => {
    expect(duration(4.25)).toBe("4.3 s");
    expect(duration(160)).toBe("2 min 40 s");
    expect(duration(3720)).toBe("1 h 2 min");
    expect(duration(null)).toBe("");
    expect(limitLabel(1800)).toBe("30 min");
    expect(limitLabel(7200)).toBe("2 h");
  });
});
