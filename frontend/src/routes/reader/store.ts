import { create } from "zustand";
import type { ReaderTheme } from "../../lib/library";

export type Tool = "select" | "area";
export type PanelTab = "notes" | "outline" | "threads" | "passes" | "questions";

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
  /** The pass review shown inside the Passes tab (M7 "Discuss this pass"); null = the passes. */
  passThread: string | null;
  /** The paper that pass review belongs to: a reader opened on another paper drops it (enterPaper). */
  passThreadPaper: number | null;
  /** The paper the reader is showing (set by the reader as it opens one). */
  paperId: number | null;
  /** thread id → the unsent text in its composer, so a remount (the wide view crossing its breakpoint) keeps it. */
  drafts: Record<string, string>;
  setDraft: (threadId: string, text: string) => void;
  /** The reader is showing `paperId`: a pass review left open from another paper is dropped. */
  enterPaper: (paperId: number) => void;
  /** M13: a question to bring into view in the Questions tab (flashed there), and a question whose passage
   * the page should show ("Show on page"); n changes on every request, so the same one can be asked twice */
  flashItem: { id: string; n: number } | null;
  showPin: { itemId: string; n: number } | null;
  showItem: (id: string) => void;
  showOnPage: (itemId: string) => void;
  setTool: (t: Tool) => void;
  setTag: (t: string) => void;
  setTheme: (t: ReaderTheme) => void;
  setPanel: (p: PanelTab | null) => void;
  togglePanel: (p: PanelTab) => void;
  openThread: (id: string | null, run?: ThreadRun) => void;
  endRun: (threadId: string) => void;
  /** Show a pass review in the Passes tab, with the run answering in it; `paperId` (default: the reader's
   * current paper) is the paper it belongs to. */
  openPassThread: (id: string | null, run?: ThreadRun, paperId?: number) => void;
  /** Track a run answering in a thread shown outside the reader's panel (the wide passes view), leaving the
   * panel as it is. */
  trackRun: (id: string, run: ThreadRun) => void;
}

export const useReader = create<ReaderState>((set, get) => ({
  tool: "select",
  tag: "key",
  theme: "light",
  panel: "notes",
  thread: null,
  threadRuns: {},
  passThread: null,
  passThreadPaper: null,
  paperId: null,
  drafts: {},
  setDraft: (threadId, text) =>
    set((s) => {
      const drafts = { ...s.drafts };
      if (text) drafts[threadId] = text;
      else delete drafts[threadId];
      return { drafts };
    }),
  enterPaper: (paperId) =>
    set((s) => (s.passThreadPaper === paperId ? { paperId } : { paperId, passThread: null, passThreadPaper: null })),
  flashItem: null,
  showPin: null,
  showItem: (id) => set((s) => ({ panel: "questions", flashItem: { id, n: (s.flashItem?.n ?? 0) + 1 } })),
  showOnPage: (itemId) => set((s) => ({ showPin: { itemId, n: (s.showPin?.n ?? 0) + 1 } })),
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
  openPassThread: (id, run, paperId) =>
    set((s) => ({
      panel: "passes",
      passThread: id,
      passThreadPaper: id ? (paperId ?? s.paperId) : null,
      threadRuns: id && run ? { ...s.threadRuns, [id]: run } : s.threadRuns,
    })),
  trackRun: (id, run) => set((s) => ({ threadRuns: { ...s.threadRuns, [id]: run } })),
  endRun: (threadId) =>
    set((s) => {
      const next = { ...s.threadRuns };
      delete next[threadId];
      return { threadRuns: next };
    }),
}));
