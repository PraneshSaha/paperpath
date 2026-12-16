import { create } from "zustand";

/** Reading focus: the tab goes full screen (browser tabs and toolbar hidden) and PaperPath hides its own
 *  sidebar and the reader's chrome, so only the paper shows. Esc (the browser leaving full screen) ends it. */
interface FocusState {
  on: boolean;
  enter: () => void;
  exit: () => void;
  toggle: () => void;
}

const fsElement = () => (typeof document !== "undefined" ? document.fullscreenElement : null);

export const useFocusMode = create<FocusState>((set, get) => ({
  on: false,
  enter: () => {
    set({ on: true });
    // full screen needs a user gesture and may be refused (or unsupported): focus still works in the page
    document.documentElement.requestFullscreen?.().catch(() => undefined);
  },
  exit: () => {
    set({ on: false });
    if (fsElement()) void document.exitFullscreen?.().catch(() => undefined);
  },
  toggle: () => (get().on ? get().exit() : get().enter()),
}));

if (typeof document !== "undefined") {
  // leaving full screen by Esc or the browser's own control ends focus too
  document.addEventListener("fullscreenchange", () => {
    if (!fsElement() && useFocusMode.getState().on) useFocusMode.setState({ on: false });
  });
}
