import { create } from "zustand";
import type { ReaderTheme } from "../../lib/library";

export type Tool = "select" | "area";
export type PanelTab = "notes" | "outline";

/** Reader UI state shared by the toolbar, the overlays and the panel. */
export interface ReaderState {
  tool: Tool;
  tag: string;
  theme: ReaderTheme;
  panel: PanelTab | null;
  setTool: (t: Tool) => void;
  setTag: (t: string) => void;
  setTheme: (t: ReaderTheme) => void;
  setPanel: (p: PanelTab | null) => void;
  togglePanel: (p: PanelTab) => void;
}

export const useReader = create<ReaderState>((set, get) => ({
  tool: "select",
  tag: "key",
  theme: "light",
  panel: "notes",
  setTool: (tool) => set({ tool }),
  setTag: (tag) => set({ tag }),
  setTheme: (theme) => set({ theme }),
  setPanel: (panel) => set({ panel }),
  togglePanel: (p) => set({ panel: get().panel === p ? null : p }),
}));
