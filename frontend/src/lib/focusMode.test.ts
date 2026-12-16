import { afterEach, describe, expect, it, vi } from "vitest";
import { useFocusMode } from "./focusMode";

afterEach(() => {
  useFocusMode.setState({ on: false });
  Object.defineProperty(document, "fullscreenElement", { configurable: true, value: null });
  vi.restoreAllMocks();
});

describe("focus mode", () => {
  it("asks for full screen and still focuses when the browser refuses", async () => {
    const req = vi.fn().mockRejectedValue(new Error("no gesture"));
    document.documentElement.requestFullscreen = req;
    useFocusMode.getState().enter();
    await Promise.resolve();
    expect(req).toHaveBeenCalled();
    expect(useFocusMode.getState().on).toBe(true);
  });

  it("ends when the browser leaves full screen (Esc)", () => {
    document.documentElement.requestFullscreen = vi.fn().mockResolvedValue(undefined);
    useFocusMode.getState().enter();
    Object.defineProperty(document, "fullscreenElement", { configurable: true, value: null });
    document.dispatchEvent(new Event("fullscreenchange"));
    expect(useFocusMode.getState().on).toBe(false);
  });

  it("leaving focus leaves full screen", () => {
    const exitFs = vi.fn().mockResolvedValue(undefined);
    document.exitFullscreen = exitFs;
    useFocusMode.setState({ on: true });
    Object.defineProperty(document, "fullscreenElement", { configurable: true, value: document.documentElement });
    useFocusMode.getState().toggle();
    expect(useFocusMode.getState().on).toBe(false);
    expect(exitFs).toHaveBeenCalled();
  });
});
