/** A primary paper's steps: passes → quiz → implementation → finish (docs/phases/M10a.md). The server holds the
 * rule (services/steps.py); this only reads it. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "./api";
import type { PassDot } from "./passes";
import { useSSE } from "./sse";

export type QuizStep = "locked" | "waiting" | "ready" | "generating" | "below" | "passed";
export type NextStep = "passes" | "quiz" | "impl" | "finish" | "finished";

export interface StepsPath {
  path_id: string;
  title: string;
  node_id: string;
  node_status: string;
  quiz: { status: QuizStep; quiz_id: string | null; score: number | null; best: number | null };
  impl: { levels: number[]; passed: number[]; required: boolean; kind: string };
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
}

export const steps = {
  get: (paperId: number, pathId?: string | null) => get<Steps>(`/papers/${paperId}/steps${pathId ? `?path_id=${encodeURIComponent(pathId)}` : ""}`),
  seen: (paperId: number) => post<void>(`/papers/${paperId}/steps/seen`),
};

/** Every event that can move a step: passes, quiz, implementation, finishing. */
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
  if (s.next === "impl") return "implementation";
  return "finishing";
}
