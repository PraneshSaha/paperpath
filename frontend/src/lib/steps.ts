/** A primary paper's steps: passes → quiz → finish (docs/phases/M10a.md, M16 §16.1.1), with the optional
 * Reproduce goal beside them (never a step). The server holds the rule (services/steps.py); this only reads it. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { del, get, post, put } from "./api";
import type { PassDot } from "./passes";
import { useSSE } from "./sse";

export type QuizStep = "locked" | "waiting" | "ready" | "generating" | "below" | "passed";
export type NextStep = "passes" | "quiz" | "finish" | "finished";

export interface StepsPath {
  path_id: string;
  title: string;
  node_id: string;
  node_status: string;
  quiz: { status: QuizStep; quiz_id: string | null; score: number | null; best: number | null };
}
/** The optional Reproduce goal (M16 §16.1.6): none → active → done. */
export type ReproduceStatus = "none" | "active" | "done";
/** Guided reproduction on one path node of the paper (M5's levels). */
export interface Guided {
  path_id: string;
  node_id: string;
  levels_passed: number;
  levels: number;
}
export interface ReproduceSummary {
  status: ReproduceStatus;
  experiments: number;
  guided: Guided[];
  /** the guided entry for the path in context (else the most levels passed) */
  current: Guided | null;
}
export interface Reproduce {
  status: ReproduceStatus;
  note: string | null;
  started_at: string | null;
  done_at: string | null;
  experiments: import("./passes").Pass4Experiment[];
  guided: Guided[];
  current: Guided | null;
}
export interface Steps {
  paper_id: number;
  primary: boolean;
  passes: { strip: PassDot[]; done: number; next: number | null };
  paths: StepsPath[];
  next: NextStep;
  finished: boolean;
  can_finish: boolean;
  missing: string[];
  reopened: boolean;
  /** display only: never in `missing`, never `next` */
  reproduce: ReproduceSummary;
}

export const steps = {
  get: (paperId: number, pathId?: string | null) => get<Steps>(`/papers/${paperId}/steps${pathId ? `?path_id=${encodeURIComponent(pathId)}` : ""}`),
  seen: (paperId: number) => post<void>(`/papers/${paperId}/steps/seen`),
};

export const reproduce = {
  get: (paperId: number, pathId?: string | null) => get<Reproduce>(`/papers/${paperId}/reproduce${pathId ? `?path_id=${encodeURIComponent(pathId)}` : ""}`),
  set: (paperId: number, status: "active" | "done", note?: string) => put<{ ok: boolean }>(`/papers/${paperId}/reproduce`, { status, note: note ?? null }),
  remove: (paperId: number) => del(`/papers/${paperId}/reproduce`),
};

/** The Reproduce goal, live (its experiments and guided levels move it). */
export function useReproduce(paperId: number, pathId?: string | null) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["reproduce", paperId, pathId ?? null], queryFn: () => reproduce.get(paperId, pathId) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["reproduce", paperId] }), ["steps.changed", "journal.changed", "impl.changed"]);
  return q;
}

/** Every event that can move a step: passes, quiz, finishing; guided levels move the Reproduce summary. */
const MOVES = ["steps.changed", "passes.changed", "quiz.changed", "path.changed", "impl.changed", "library.changed"] as const;

export function useSteps(paperId: number, pathId?: string | null) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["steps", paperId, pathId ?? null], queryFn: () => steps.get(paperId, pathId) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["steps", paperId] }), [...MOVES]);
  return q;
}

/** The words for what's next, for toasts and the "before you finish" list. */
export function nextWords(s: Steps): string {
  if (s.next === "passes") return `pass ${s.passes.next}`;
  if (s.next === "quiz") return "the quiz";
  return "finishing";
}
