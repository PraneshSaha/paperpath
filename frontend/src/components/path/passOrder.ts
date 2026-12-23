/** Which passes are open, and which one the wide view shows (docs/phases/M7.md §7.8). One rule for the
 * reader's accordion and the wide view: on a primary paper (`inOrder`) a pass opens once the one before it is
 * done; otherwise nothing locks. Passes are numbered 1–5; `strip` is the five dots, "done" where marked done. */
import type { PassDot } from "../../lib/passes";

/** The first pass not done (1-based), or null when all five are done. */
export function firstOpenPass(strip: readonly PassDot[]): number | null {
  const i = strip.findIndex((s) => s !== "done");
  return i === -1 ? null : i + 1;
}

/** Is pass `n` locked? Only on a primary paper, and only after the first pass not done. */
export function isPassLocked(strip: readonly PassDot[], n: number, inOrder: boolean): boolean {
  if (!inOrder) return false;
  const first = firstOpenPass(strip);
  return first !== null && n > first;
}

/** The pass to show: the asked-for one when it exists and is open; else the first not done; all done: pass 5. */
export function shownPass(strip: readonly PassDot[], inOrder: boolean, asked?: number | null): number {
  const count = strip.length || 5;
  if (asked && Number.isInteger(asked) && asked >= 1 && asked <= count && !isPassLocked(strip, asked, inOrder)) return asked;
  return firstOpenPass(strip) ?? count;
}
