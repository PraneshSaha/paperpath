/** Pure helpers for the reader (unit-tested): selection rects, coordinate mapping, heartbeat gate. */

export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/**
 * Turn a selection's client rects into one box per line. Text layers produce a rect per span (often
 * overlapping, sometimes zero-sized, sometimes a huge one for the end-of-content node); this drops the
 * junk (anything thicker than a line), groups rects that share a line (≥50% vertical overlap) and joins them.
 */
export function mergeRects(rects: readonly Box[], maxThickness = Infinity): Box[] {
  // a line's thin side is its glyph height (its width when the page is rotated); anything thicker is junk
  const ok = rects.filter((r) => {
    const w = r.right - r.left;
    const h = r.bottom - r.top;
    return w >= 1 && h >= 1 && Math.min(w, h) <= maxThickness;
  });
  const sorted = [...ok].sort((a, b) => a.top - b.top || a.left - b.left);
  const lines: Box[] = [];
  for (const r of sorted) {
    const h = r.bottom - r.top;
    const line = lines.find((l) => {
      const overlap = Math.min(l.bottom, r.bottom) - Math.max(l.top, r.top);
      return overlap >= 0.5 * Math.min(h, l.bottom - l.top);
    });
    if (line) {
      line.left = Math.min(line.left, r.left);
      line.right = Math.max(line.right, r.right);
      line.top = Math.min(line.top, r.top);
      line.bottom = Math.max(line.bottom, r.bottom);
    } else lines.push({ ...r });
  }
  return lines.sort((a, b) => a.top - b.top);
}

/** The box around several boxes. */
export function union(boxes: readonly Box[]): Box | null {
  if (!boxes.length) return null;
  return boxes.reduce((u, b) => ({
    left: Math.min(u.left, b.left),
    top: Math.min(u.top, b.top),
    right: Math.max(u.right, b.right),
    bottom: Math.max(u.bottom, b.bottom),
  }));
}

export function contains(b: Box, x: number, y: number, pad = 0): boolean {
  return x >= b.left - pad && x <= b.right + pad && y >= b.top - pad && y <= b.bottom + pad;
}

/** pdf.js PageViewport subset used here. */
export interface ViewportLike {
  convertToPdfPoint(x: number, y: number): number[];
  convertToViewportPoint(x: number, y: number): number[];
}

/** A page-relative CSS box → PDF user-space rect [x0, y0, x1, y1] (y up, normalised). */
export function toPdfRect(vp: ViewportLike, b: Box): [number, number, number, number] {
  const [ax, ay] = vp.convertToPdfPoint(b.left, b.top);
  const [bx, by] = vp.convertToPdfPoint(b.right, b.bottom);
  const r = (v: number) => Math.round(v * 100) / 100;
  return [r(Math.min(ax, bx)), r(Math.min(ay, by)), r(Math.max(ax, bx)), r(Math.max(ay, by))];
}

/** A PDF user-space rect → a page-relative CSS box (handles rotation through the viewport). */
export function toCssBox(vp: ViewportLike, rect: readonly number[]): Box {
  const [x0, y0] = vp.convertToViewportPoint(rect[0], rect[1]);
  const [x1, y1] = vp.convertToViewportPoint(rect[2], rect[3]);
  return { left: Math.min(x0, x1), top: Math.min(y0, y1), right: Math.max(x0, x1), bottom: Math.max(y0, y1) };
}

/** Send a reading heartbeat only while the tab is visible and focused and the reader did something recently. */
export function shouldBeat(s: { visible: boolean; focused: boolean; lastInput: number; now: number }, idleMs = 60_000): boolean {
  return s.visible && s.focused && s.now - s.lastInput < idleMs;
}
