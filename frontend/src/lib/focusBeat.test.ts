import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BEAT_MS, IDLE_MS, shouldBeat, useFocusBeat } from "./focusBeat";

describe("shouldBeat (the reader's idle rule, M15 common code)", () => {
  const now = 1_000_000;
  it("needs visible, focused and recent input", () => {
    expect(shouldBeat({ visible: true, focused: true, lastInput: now - 5_000, now })).toBe(true);
    expect(shouldBeat({ visible: false, focused: true, lastInput: now, now })).toBe(false);
    expect(shouldBeat({ visible: true, focused: false, lastInput: now, now })).toBe(false);
    expect(shouldBeat({ visible: true, focused: true, lastInput: now - IDLE_MS - 1, now })).toBe(false);
  });
});

describe("useFocusBeat", () => {
  let visible: DocumentVisibilityState = "visible";
  let focused = true;
  beforeEach(() => {
    vi.useFakeTimers();
    visible = "visible";
    focused = true;
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visible);
    vi.spyOn(document, "hasFocus").mockImplementation(() => focused);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("beats while visible, focused and recently active, and not otherwise", () => {
    const onBeat = vi.fn();
    renderHook(() => useFocusBeat(onBeat));
    vi.advanceTimersByTime(BEAT_MS);
    expect(onBeat).toHaveBeenCalledTimes(1);
    visible = "hidden";
    vi.advanceTimersByTime(BEAT_MS);
    expect(onBeat).toHaveBeenCalledTimes(1);
    visible = "visible";
    focused = false;
    vi.advanceTimersByTime(BEAT_MS);
    expect(onBeat).toHaveBeenCalledTimes(1);
    focused = true;
    vi.advanceTimersByTime(IDLE_MS); // a minute with no input: idle
    const n = onBeat.mock.calls.length;
    vi.advanceTimersByTime(BEAT_MS * 2);
    expect(onBeat.mock.calls.length).toBe(n);
  });

  it("hears a scroll inside a nested scroller (capture), and stops listening on unmount", () => {
    const onBeat = vi.fn();
    const inner = document.createElement("div");
    document.body.appendChild(inner);
    const { unmount } = renderHook(() => useFocusBeat(onBeat));
    vi.advanceTimersByTime(IDLE_MS + BEAT_MS); // idle by now
    const idle = onBeat.mock.calls.length;
    inner.dispatchEvent(new Event("scroll", { bubbles: false }));
    vi.advanceTimersByTime(BEAT_MS);
    expect(onBeat.mock.calls.length).toBe(idle + 1);
    const remove = vi.spyOn(document, "removeEventListener");
    unmount();
    expect(remove.mock.calls.map((c) => c[0]).sort()).toEqual(["keydown", "pointerdown", "scroll", "wheel"]);
    vi.advanceTimersByTime(BEAT_MS * 3);
    expect(onBeat.mock.calls.length).toBe(idle + 1);
    inner.remove();
  });
});
