import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useMediaQuery } from "./useMediaQuery";

type Listener = () => void;

function fakeMatchMedia(initial: boolean) {
  let matches = initial;
  const listeners = new Set<Listener>();
  window.matchMedia = ((query: string) => ({
    get matches() {
      return matches;
    },
    media: query,
    addEventListener: (_: string, l: Listener) => listeners.add(l),
    removeEventListener: (_: string, l: Listener) => listeners.delete(l),
  })) as unknown as typeof window.matchMedia;
  return {
    set(v: boolean) {
      matches = v;
      listeners.forEach((l) => l());
    },
    listening: () => listeners.size,
  };
}

const original = window.matchMedia;
afterEach(() => {
  window.matchMedia = original;
});

describe("useMediaQuery (the wide view's column vs drawer)", () => {
  it("follows the query as the window changes, and stops listening on unmount", () => {
    const mm = fakeMatchMedia(true);
    const { result, unmount } = renderHook(() => useMediaQuery("(min-width: 1100px)"));
    expect(result.current).toBe(true);
    act(() => mm.set(false));
    expect(result.current).toBe(false);
    unmount();
    expect(mm.listening()).toBe(0);
  });

  it("is false where matchMedia doesn't exist", () => {
    // @ts-expect-error: jsdom-like environment without matchMedia
    window.matchMedia = undefined;
    const { result } = renderHook(() => useMediaQuery("(min-width: 1100px)"));
    expect(result.current).toBe(false);
  });
});
