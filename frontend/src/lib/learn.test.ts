import { describe, expect, it } from "vitest";
import { heatColumns, localDay, nowReading, readingSub, reminderDue, ringDash, sparkPath, type HeatDay, type ReadingPaper } from "./learn";

describe("ringDash", () => {
  it("fills in proportion and caps at a full circle", () => {
    const [on, c] = ringDash(10, 20, 10);
    expect(c).toBeCloseTo(2 * Math.PI * 10);
    expect(on).toBeCloseTo(c / 2);
    expect(ringDash(50, 20, 10)[0]).toBeCloseTo(c);
    expect(ringDash(5, 0, 10)[0]).toBe(0);
  });
});

describe("heatColumns", () => {
  const day = (iso: string): HeatDay => ({ day: iso, points: 1, goal: 1, level: 1 });
  it("pads the first week so weekdays line up (Sunday on top)", () => {
    // 2026-03-04 is a Wednesday
    const cols = heatColumns(["2026-03-04", "2026-03-05", "2026-03-06", "2026-03-07", "2026-03-08"].map(day));
    expect(cols[0].slice(0, 3)).toEqual([null, null, null]);
    expect(cols[0][3]?.day).toBe("2026-03-04");
    expect(cols[1][0]?.day).toBe("2026-03-08");
  });
  it("gives 26-27 columns for 182 days", () => {
    const start = new Date("2026-01-04T12:00:00");
    const days = Array.from({ length: 182 }, (_, i) => day(localDay(new Date(start.getTime() + i * 864e5))));
    expect(heatColumns(days).length).toBe(26);
  });
});

describe("sparkPath", () => {
  it("scales into the box and needs two points", () => {
    expect(sparkPath([5], 100, 20)).toBe("");
    const pts = (d: string) => d.split(" ").map((seg) => seg.slice(1).split(",").map(Number) as [number, number]);
    const d = pts(sparkPath([10, 30, 20, 5], 100, 20));
    expect(d).toHaveLength(4);
    // every point stays inside the 2px padding box
    for (const [x, y] of d) {
      expect(x).toBeGreaterThanOrEqual(2);
      expect(x).toBeLessThanOrEqual(98);
      expect(y).toBeGreaterThanOrEqual(2);
      expect(y).toBeLessThanOrEqual(18);
    }
    // spans the full width, left to right
    expect(d[0][0]).toBeCloseTo(2);
    expect(d.at(-1)![0]).toBeCloseTo(98);
    for (let i = 1; i < d.length; i++) expect(d[i][0]).toBeGreaterThan(d[i - 1][0]);
    // max touches the top, min the bottom (SVG y grows downwards)
    expect(d[1][1]).toBeCloseTo(2);
    expect(d[3][1]).toBeCloseTo(18);
    expect(d[2][1]).toBeGreaterThan(d[1][1]);
    // a flat series doesn't divide by zero
    for (const [, y] of pts(sparkPath([7, 7, 7], 100, 20))) expect(Number.isFinite(y)).toBe(true);
  });
});

describe("reminderDue", () => {
  const s = { reminder_enabled: true, reminder_time: "21:00" };
  const at = (h: number) => new Date(2026, 2, 4, h, 5);
  it("fires once after the time on days the goal isn't met", () => {
    expect(reminderDue(s, at(20), false, null)).toBe(false);
    expect(reminderDue(s, at(21), false, null)).toBe(true);
    expect(reminderDue(s, at(21), true, null)).toBe(false);
    expect(reminderDue(s, at(22), false, "2026-03-04")).toBe(false);
    expect(reminderDue({ ...s, reminder_enabled: false }, at(22), false, null)).toBe(false);
  });
});

describe("now reading", () => {
  const paper = (id: number, over: Partial<ReadingPaper> = {}): ReadingPaper => ({
    paper_id: id, node_id: null, title: `Paper ${id}`, short: `P${id}`, year: 2020, page: 3, pages: 13,
    last_read_at: "2026-12-20T05:00:00+00:00", quiz: null, ...over,
  }); // prettier-ignore
  const day = () => "Today";

  it("lists what was read, and falls back to the path's next paper only when nothing was", () => {
    const now = { id: "n1", paper_id: 9, status: "available", spine: true, title: "Nine", short: "N", year: 2021,
                  page: null, pages: 20, notes: 0, threads: 0, quiz: null }; // prettier-ignore
    const path = { id: "p", title: "t", done: 0, total: 1, spine: [], now, up_next: null, concepts: { mastered: 0, total: 0 } };
    expect(nowReading({ reading: [paper(1), paper(2)], path }).map((r) => r.paper_id)).toEqual([1, 2]);
    expect(nowReading({ reading: [], path }).map((r) => [r.paper_id, r.node_id])).toEqual([[9, "n1"]]);
    expect(nowReading({ reading: [], path: null })).toEqual([]);
    expect(nowReading(undefined)).toEqual([]);
  });

  it("says where you are, a waiting quiz first", () => {
    expect(readingSub(paper(1), day)).toMatch(/p\.3 of 13.*today/);
    expect(readingSub(paper(1, { quiz: "ready" }), day)).toBe("quiz ready");
    expect(readingSub(paper(1, { page: null }), day)).toBe("start reading");
    expect(readingSub(paper(1, { last_read_at: null }), day)).not.toContain("·");
    expect(readingSub(paper(1), () => "13 Dec")).toBe("p.3 of 13 · 13 Dec");
  });
});
