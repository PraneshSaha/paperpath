/** Primary papers, the five passes and the question bank (docs/phases/M7.md): API, types, live hooks. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { del, download, get, patch, post, put } from "./api";
import { useSSE } from "./sse";

const enc = encodeURIComponent;

/** PaperPath suggests (a topic path's landmarks); only the learner makes a paper primary. */
export type PrimaryState = "primary" | "suggested" | "dismissed" | "none";
/** One dot per pass. */
export type PassDot = "done" | "started" | "open";

export interface PassQuestion {
  key: string;
  text: string;
}
export interface PassSpec {
  key: "p1" | "p2" | "p3" | "p4" | "p5";
  title: string;
  hint: string;
  questions?: PassQuestion[];
  dimensions?: boolean;
}
export interface Dimension {
  id: string;
  name: string;
  question: string;
  source: "agent" | "learner";
}
export type DimsStatus = "proposing" | "ready" | "failed" | "no_model" | null;
export interface PaperPasses {
  paper_id: number;
  title: string;
  passes: PassSpec[];
  path: { id: string; title: string; dims_status: DimsStatus; dims_error: string | null; state: PrimaryState } | null;
  primary_on: { id: string; title: string }[];
  dimensions: Dimension[];
  suggestions: Dimension[];
  answers: Record<string, string>;
  done: number[];
  strip: PassDot[];
}
export interface Comparison {
  dimensions: Dimension[];
  rows: { paper_id: number; title: string; year: number | null; cells: Record<string, string> }[];
  status: DimsStatus;
  error: string | null;
}

export type ItemKind = "question" | "experiment";
export type ItemStatus = "open" | "exploring" | "answered" | "dropped";
export interface ResearchItem {
  id: string;
  kind: ItemKind;
  text: string;
  status: ItemStatus;
  notes: string;
  path: { id: string; title: string } | null;
  source: { paper_id: number | null; paper_title: string | null; key: string | null; label: string | null } | null;
  quote: string | null;
  papers: { id: number; title: string; year: number | null }[];
  created_at: string;
  updated_at: string;
  /** M8: the path built toward it. */
  child: { id: string; title: string; status: string } | null;
  /** M9a: the experiment started from it. */
  experiment?: { id: string; title: string } | null;
}
export interface ItemList {
  items: ResearchItem[];
  counts: Record<"all" | ItemStatus, number>;
  /** Paths that have items: the filter. */
  paths: { id: string; title: string }[];
  /** Every live path, newest first: the New question form. */
  all_paths: { id: string; title: string }[];
}
export interface NewItem {
  kind: ItemKind;
  text: string;
  path_id?: string | null;
  source_paper_id?: number | null;
  source_key?: string | null;
  source_quote?: string | null;
  paper_ids?: number[];
}

/** Pass 2's answer key for a dimension (the server's passes.dim_key). */
export const dimKey = (dimId: string) => `p2.${dimId}`;
/** Pass number (1–5) of an answer key like "p3.assumptions". */
export const passOf = (key: string) => Number(key[1]);

export const passes = {
  setPrimary: (pathId: string, paperId: number, value: boolean | null) =>
    put<{ state: PrimaryState }>(`/paths/${enc(pathId)}/primary/${paperId}`, { value }),
  acceptAll: (pathId: string) => post<{ marked: number[] }>(`/paths/${enc(pathId)}/primary/accept-all`),
  paper: (paperId: number, pathId?: string | null) =>
    get<PaperPasses>(`/papers/${paperId}/passes${pathId ? `?path_id=${enc(pathId)}` : ""}`),
  answer: (paperId: number, key: string, text: string) => put<{ ok: boolean; strip: PassDot[] }>(`/papers/${paperId}/passes/answers/${enc(key)}`, { text }),
  done: (paperId: number, passNo: number, done: boolean) => put<{ strip: PassDot[] }>(`/papers/${paperId}/passes/${passNo}/done`, { done }),
  comparison: (pathId: string) => get<Comparison>(`/paths/${enc(pathId)}/comparison`),
  addDimension: (pathId: string, name: string, question: string) => post<{ id: string }>(`/paths/${enc(pathId)}/dimensions`, { name, question }),
  updateDimension: (pathId: string, id: string, name: string, question: string) =>
    put<{ ok: boolean }>(`/paths/${enc(pathId)}/dimensions/${enc(id)}`, { name, question }),
  removeDimension: (pathId: string, id: string) => del(`/paths/${enc(pathId)}/dimensions/${enc(id)}`),
  keepDimension: (pathId: string, id: string) => post<{ ok: boolean }>(`/paths/${enc(pathId)}/dimensions/${enc(id)}/keep`),
  propose: (pathId: string) => post<{ job_id: string | null }>(`/paths/${enc(pathId)}/dimensions/propose`, { more: true }),
  /** the paper's notes and passes as Markdown (server names the file) */
  saveNotes: (paperId: number) => download(`/papers/${paperId}/notes.md`, "notes.md"),
};

export const bank = {
  list: (f: { status?: ItemStatus; kind?: ItemKind; path_id?: string; paper_id?: number } = {}) => {
    const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v != null && v !== "").map(([k, v]) => [k, String(v)]));
    return get<ItemList>(`/research-items${q.size ? `?${q}` : ""}`);
  },
  create: (body: NewItem) => post<{ id: string }>(`/research-items`, body),
  update: (id: string, body: Partial<Pick<ResearchItem, "text" | "status" | "kind" | "notes">>) => patch<{ ok: boolean }>(`/research-items/${enc(id)}`, body),
  remove: (id: string) => del(`/research-items/${enc(id)}`),
  linkPaper: (id: string, paperId: number) => put<{ ok: boolean }>(`/research-items/${enc(id)}/papers/${paperId}`, {}),
  unlinkPaper: (id: string, paperId: number) => del(`/research-items/${enc(id)}/papers/${paperId}`),
  fromOpenProblem: (problemId: string) => post<{ id: string }>(`/open-problems/${enc(problemId)}/to-bank`),
};

/** One paper's passes; refreshes when dimensions arrive or passes change elsewhere. */
export function usePaperPasses(paperId: number, pathId: string | null) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["passes", paperId, pathId], queryFn: () => passes.paper(paperId, pathId) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["passes", paperId] }), ["passes.changed"]);
  return q;
}

export function useComparison(pathId: string, enabled = true) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["comparison", pathId], queryFn: () => passes.comparison(pathId), enabled });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["comparison", pathId] }), ["passes.changed"]);
  return q;
}
