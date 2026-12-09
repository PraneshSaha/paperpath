import { create } from "zustand";
import type { ReaderTheme } from "../../lib/library";

export type Tool = "select" | "area";
export type PanelTab = "notes" | "outline" | "threads";

/** A run answering in a thread, with what was asked (the thread only saves it once the answer is done). */
export interface ThreadRun {
  runId: string;
  question?: string;
  quote?: string;
}

/** Reader UI state shared by the toolbar, the overlays and the panel. */
export interface ReaderState {
  tool: Tool;
  tag: string;
  theme: ReaderTheme;
  panel: PanelTab | null;
  /** The thread shown in the Threads tab (null = the list). */
  thread: string | null;
  /** thread id → the run currently answering in it. */
  threadRuns: Record<string, ThreadRun>;
  setTool: (t: Tool) => void;
  setTag: (t: string) => void;
  setTheme: (t: ReaderTheme) => void;
  setPanel: (p: PanelTab | null) => void;
  togglePanel: (p: PanelTab) => void;
  openThread: (id: string | null, run?: ThreadRun) => void;
  endRun: (threadId: string) => void;
}

export const useReader = create<ReaderState>((set, get) => ({
  tool: "select",
  tag: "key",
  theme: "light",
  panel: "notes",
  thread: null,
  threadRuns: {},
  setTool: (tool) => set({ tool }),
  setTag: (tag) => set({ tag }),
  setTheme: (theme) => set({ theme }),
  setPanel: (panel) => set({ panel }),
  togglePanel: (p) => set({ panel: get().panel === p ? null : p }),
  openThread: (id, run) =>
    set((s) => ({
      panel: "threads",
      thread: id,
      threadRuns: id && run ? { ...s.threadRuns, [id]: run } : s.threadRuns,
    })),
  endRun: (threadId) =>
    set((s) => {
      const next = { ...s.threadRuns };
      delete next[threadId];
      return { threadRuns: next };
    }),
}));
