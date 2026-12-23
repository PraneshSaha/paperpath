import { describe, expect, it } from "vitest";
import { mergeRects, shouldBeat, toCssBox, toPdfRect, union, sameLineOverlap, rectsOverlap, layoutMargin } from "./geometry";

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

describe("question marks (M13)", () => {
  it("a selection tail reaching into the next line doesn't count as that line", () => {
    const line2 = [72, 687, 300, 697];
    const tallTail = [72, 696, 300, 712];
    expect(sameLineOverlap(line2, tallTail)).toBe(false);
    expect(sameLineOverlap([72, 700, 300, 710], tallTail)).toBe(true);
    expect(rectsOverlap([[72, 700, 300, 710]], [[400, 700, 500, 710]])).toBe(false);
  });

  it("a one-line passage's note icon, question chip and thread chip sit side by side", () => {
    const pos = layoutMargin([
      { key: "t:1", column: "thread", top: 100 },
      { key: "q:1", column: "question", top: 100 },
      { key: "n:1", column: "note", top: 100 },
    ]);
    const n = pos.get("n:1")!, q = pos.get("q:1")!, t = pos.get("t:1")!;
    expect([n.top, q.top, t.top]).toEqual([100, 100, 100]);
    expect(n.right).toBeLessThan(q.right); // the note icon is outermost
    expect(q.right + 30).toBeLessThanOrEqual(t.right); // a "? 12" chip fits between them
    // with no question chip on its line, a thread chip stays where it always was
    expect(layoutMargin([{ key: "t:1", column: "thread", top: 100 }]).get("t:1")!.right).toBeLessThan(t.right);
  });

  it("chips of one column on adjacent lines stack, in a stable order", () => {
    const items = [
      { key: "b", column: "question" as const, top: 104 },
      { key: "a", column: "question" as const, top: 100 },
      { key: "c", column: "question" as const, top: 100 },
    ];
    const pos = layoutMargin(items);
    expect(pos.get("a")!.top).toBe(100);
    expect(pos.get("c")!.top).toBe(120);
    expect(pos.get("b")!.top).toBe(140);
    expect(layoutMargin([...items].reverse())).toEqual(pos);
  });
});
