/** Focus time (docs/phases/M15.md §15.1.3): one 15 s heartbeat and one idle rule for every page that counts.
 * The reader sends its progress PUT; the wide passes view, an experiment's pages and a discussion send
 * `POST /focus`. The server keeps one slot per 15 s, so two tabs never count twice. */
import { useEffect, useRef } from "react";
import { post } from "./api";

export const BEAT_MS = 15_000;
export const IDLE_MS = 60_000;
const INPUT = ["pointerdown", "keydown", "wheel", "scroll"] as const;

/** Beat only while the tab is visible and focused and there was input in the last minute. */
export function shouldBeat(s: { visible: boolean; focused: boolean; lastInput: number; now: number }, idleMs = IDLE_MS): boolean {
  return s.visible && s.focused && s.now - s.lastInput < idleMs;
}

/** Calls `onBeat` every 15 s while `shouldBeat` holds. Input is heard on `document` in the capture phase,
 * so a scroll inside any nested scroller counts (scroll doesn't bubble). Input inside a sandboxed iframe
 * (notebook HTML output, TensorBoard) never reaches the page: a minute spent only there reads as idle. */
export function useFocusBeat(onBeat: () => void, enabled = true): void {
  const cb = useRef(onBeat);
  cb.current = onBeat;
  useEffect(() => {
    if (!enabled) return;
    let last = Date.now();
    const mark = () => {
      last = Date.now();
    };
    const opts: AddEventListenerOptions = { capture: true, passive: true };
    for (const t of INPUT) document.addEventListener(t, mark, opts);
    const id = setInterval(() => {
      if (shouldBeat({ visible: document.visibilityState === "visible", focused: document.hasFocus(), lastInput: last, now: Date.now() })) cb.current();
    }, BEAT_MS);
    return () => {
      clearInterval(id);
      for (const t of INPUT) document.removeEventListener(t, mark, opts);
    };
  }, [enabled]);
}

export type FocusTarget = { paper_id: number } | { experiment_id: string } | { discussion_id: string };

/** A page about one paper, experiment or discussion: its focus counts (no points; reading earns those). */
export function useFocusOn(target: FocusTarget | null): void {
  const t = useRef(target);
  t.current = target;
  useFocusBeat(() => {
    if (t.current) void post("/focus", { ...t.current, active_s: BEAT_MS / 1000 }).catch(() => undefined);
  }, target !== null);
}
