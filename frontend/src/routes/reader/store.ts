import { create } from "zustand";
import type { ReaderTheme } from "../../lib/library";

export type Tool = "select" | "area";
export type PanelTab = "notes" | "outline" | "threads" | "passes" | "questions";

/** A run answering in a thread, with what was asked (the thread only saves it once the answer is done). */
export interface ThreadRun {
  runId: string;
  question?: string;
  quote?: string;
  /** M14b: the reply was linked to answer n ("2") or the whole pass ("pass"), so the pending turn shows it */
  about?: string;
}

/** A thread's unsent reply: its text and, in a pass review, the answer it's linked to ("Replying about": a
 * question key or "pass"; M14b §14.6). Kept so a remount (the wide view crossing its breakpoint, the reader's
 * Edit answer round trip) loses neither. */
export interface Draft {
  text: string;
  about: string | null;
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
  /** thread id → its unsent reply (text, and the answer it's linked to). */
  drafts: Record<string, Draft>;
  setDraft: (threadId: string, text: string) => void;
  /** Link (or unlink, null) a thread's unsent reply to an answer: a question key or "pass". */
  setAbout: (threadId: string, about: string | null) => void;
  /** The reader is showing `paperId`: a pass review left open from another paper is dropped. */
  enterPaper: (paperId: number) => void;
  /** M14b: the pass review the reader's Edit answer came from ("← Back to Pass N review"), and the answer box
   * to open and flash in the Passes tab (n changes on every request). Cleared on Back, a new Discuss and
   * entering another paper. */
  returnPassThread: string | null;
  focusAnswer: { key: string; n: number } | null;
  /** Edit answer from a pass review in the reader's panel: show the passes with that box, and a way back. */
  editAnswer: (threadId: string, key: string) => void;
  /** Back to the review (it opens in the Passes tab), or drop the way back (`reopen` false). */
  leaveAnswer: (reopen: boolean) => void;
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

/** Numbers Edit answer requests (never reused, so each one is shown once). */
let focusSeq = 0;

/** A draft with `part` applied; dropped once it holds neither text nor a link. */
function withDraft(drafts: Record<string, Draft>, id: string, part: Partial<Draft>): Record<string, Draft> {
  const d: Draft = { ...(drafts[id] ?? { text: "", about: null }), ...part };
  const next = { ...drafts };
  if (d.text || d.about) next[id] = d;
  else delete next[id];
  return next;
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
  setDraft: (threadId, text) => set((s) => ({ drafts: withDraft(s.drafts, threadId, { text }) })),
  setAbout: (threadId, about) => set((s) => ({ drafts: withDraft(s.drafts, threadId, { about }) })),
  enterPaper: (paperId) =>
    set((s) =>
      s.passThreadPaper === paperId
        ? { paperId, returnPassThread: null, focusAnswer: null }
        : { paperId, passThread: null, passThreadPaper: null, returnPassThread: null, focusAnswer: null },
    ),
  returnPassThread: null,
  focusAnswer: null,
  editAnswer: (threadId, key) =>
    set((s) => ({ panel: "passes", passThread: null, thread: s.thread === threadId ? null : s.thread, returnPassThread: threadId, focusAnswer: { key, n: ++focusSeq } })),
  leaveAnswer: (reopen) =>
    set((s) => ({
      returnPassThread: null,
      focusAnswer: null,
      ...(reopen && s.returnPassThread ? { panel: "passes" as const, passThread: s.returnPassThread, passThreadPaper: s.paperId } : {}),
    })),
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
