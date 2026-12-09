import { describe, expect, it } from "vitest";
import { mergeRects, shouldBeat, toCssBox, toPdfRect, union } from "./geometry";

const r = (left: number, top: number, right: number, bottom: number) => ({ left, top, right, bottom });

describe("mergeRects", () => {
  it("joins spans on the same line and keeps lines apart", () => {
    const out = mergeRects([r(10, 100, 50, 112), r(52, 101, 90, 112), r(10, 116, 70, 128)]);
    expect(out).toEqual([r(10, 100, 90, 112), r(10, 116, 70, 128)]);
  });
  it("drops zero-size and oversized rects (end-of-content nodes)", () => {
    const out = mergeRects([r(0, 0, 0, 10), r(5, 5, 6, 5.5), r(0, 0, 600, 800), r(10, 10, 40, 22)], 100);
    expect(out).toEqual([r(10, 10, 40, 22)]);
  });
  it("keeps a tall, thin line of rotated text", () => {
    expect(mergeRects([r(100, 50, 112, 330)], 40)).toEqual([r(100, 50, 112, 330)]);
  });
  it("does not merge lines that only touch", () => {
    expect(mergeRects([r(0, 0, 10, 10), r(0, 9, 10, 19)])).toHaveLength(2);
  });
});

describe("union", () => {
  it("bounds every box, and is null for none", () => {
    expect(union([r(1, 2, 3, 4), r(0, 5, 2, 9)])).toEqual(r(0, 2, 3, 9));
    expect(union([])).toBeNull();
  });
});

describe("pdf <-> css mapping", () => {
  // scale 2, page 300 tall, y flipped: a stand-in for pdf.js's PageViewport (no rotation)
  const vp = {
    convertToPdfPoint: (x: number, y: number) => [x / 2, 300 - y / 2],
    convertToViewportPoint: (x: number, y: number) => [x * 2, (300 - y) * 2],
  };
  it("round-trips a box", () => {
    const pdf = toPdfRect(vp, r(20, 40, 120, 60));
    expect(pdf).toEqual([10, 270, 60, 280]);
    expect(toCssBox(vp, pdf)).toEqual(r(20, 40, 120, 60));
  });
});

describe("shouldBeat", () => {
  const now = 1_000_000;
  it("needs visible, focused and recent input", () => {
    expect(shouldBeat({ visible: true, focused: true, lastInput: now - 5_000, now })).toBe(true);
    expect(shouldBeat({ visible: false, focused: true, lastInput: now, now })).toBe(false);
    expect(shouldBeat({ visible: true, focused: false, lastInput: now, now })).toBe(false);
    expect(shouldBeat({ visible: true, focused: true, lastInput: now - 61_000, now })).toBe(false);
  });
});
