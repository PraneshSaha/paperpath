/** The open-problems stage (docs/phases/M6.md §1.4–1.6): API, types, the live opponent stream. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { get, post } from "./api";
import { useSSE, type BusEvent } from "./sse";

const enc = encodeURIComponent;

export interface PaperRef {
  paper_id: number;
  title: string;
  year: number | null;
  kind: "frontier" | "survey" | "recent";
  read_from: string;
}
export interface OpenProblem {
  id: string;
  n: number;
  statement: string;
  why_hard: string;
  sources: PaperRef[];
  attacked_by: PaperRef[];
  revealed: boolean;
  child_path_id: string | null;
  /** M8: the Questions item made from it, if any. */
  bank_item_id: string | null;
}
export interface Score {
  score: number;
  why: string;
}
export interface Assessment {
  coverage: Score;
  depth: Score;
  evidence: Score;
  calibration: Score;
  originality: Score;
  verdict: string;
  misconceptions: string[];
  missed: number[];
  total: number;
}
export interface Session {
  id: string;
  discussion_id: string | null;
  path_id: string;
  initial_answer: string;
  status: "debating" | "assessing" | "assessed";
  turns: number;
  transcript: { who: "learner" | "opponent"; text: string }[];
  assessment: Assessment | null;
  points_awarded: number;
  running: boolean;
  created_at: string;
  completed_at: string | null;
}
export interface Stage {
  path_id: string;
  title: string;
  path_status: string;
  unlocked: boolean;
  spine_total: number;
  spine_left: number;
  next_title: string | null;
  prompt: string;
  mining: { status: "mining" | "ready" | "failed" | null; error: string | null; count: number };
  session: Session | null;
  min_turns: number;
  max_turns: number;
  problems: OpenProblem[];
}
export type ExtendKind = "frontier" | "deeper" | "weak_concept" | "open_problem";

export const openProblems = {
  stage: (pathId: string) => get<Stage>(`/paths/${enc(pathId)}/open-problems`),
  mine: (pathId: string) => post<{ job_id: string | null }>(`/paths/${enc(pathId)}/open-problems/mine`),
  start: (pathId: string, answer: string) => post<{ session_id: string }>(`/paths/${enc(pathId)}/open-problems/session`, { answer }),
  reply: (sid: string, text: string) => post<{ ok: boolean }>(`/socratic/${enc(sid)}/reply`, { text }),
  done: (sid: string) => post<{ ok: boolean }>(`/socratic/${enc(sid)}/done`),
  stop: (sid: string) => post<{ stopped: boolean }>(`/socratic/${enc(sid)}/stop`),
  again: (sid: string) => post<{ ok: boolean }>(`/socratic/${enc(sid)}/again`),
  extend: (pathId: string, kind: ExtendKind, ref?: string) =>
    post<{ id: string; job_id: string; topic: string }>(`/paths/${enc(pathId)}/extend`, { kind, ref }),
};

export function useStage(pathId: string) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["open-problems", pathId], queryFn: () => openProblems.stage(pathId) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["open-problems", pathId] }), ["discussion.changed", "socratic.changed", "socratic.error", "job.status"]);
  return q;
}

/** The opponent's reply as it streams in (cleared when the turn ends), and whether the learner stopped it.
 * The debate runs on the discussion engine (M10-3): its turns arrive as `discussion.*` for its discussion;
 * an assessment that fails says so as `socratic.error` for the session. */
export function useOpponentStream(session: Pick<Session, "id" | "discussion_id"> | null) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [stopped, setStopped] = useState(false);
  useSSE(
    (e: BusEvent) => {
      const d = e as BusEvent & { session_id?: string; discussion_id?: string; text?: string; message?: string; turn?: { speaker: string; status: string } };
      if (!session) return;
      if (e.type === "socratic.error") {
        if (d.session_id !== session.id) return;
        setText("");
        setError(d.message ?? "Something went wrong.");
        return;
      }
      if (!session.discussion_id || d.discussion_id !== session.discussion_id) return;
      if (e.type === "discussion.delta") {
        setError(null);
        setStopped(false);
        setText((t) => t + (d.text ?? ""));
      } else if (e.type === "discussion.turn" && d.turn?.speaker === "agent") {
        if (d.turn.status === "running") {
          setText("");
          setError(null);
          setStopped(false);
          return;
        }
        setText("");
        setStopped(d.turn.status === "cancelled");
        void qc.invalidateQueries({ queryKey: ["open-problems"] });
      } else if (e.type === "discussion.error") {
        setText("");
        setError(d.message ?? "Something went wrong.");
      }
    },
    ["discussion.delta", "discussion.turn", "discussion.error", "socratic.error"],
  );
  return {
    text,
    error,
    stopped,
    clearError: () => {
      setError(null);
      setStopped(false);
    },
  };
}

export const RUBRIC: { key: "coverage" | "depth" | "evidence" | "calibration" | "originality"; label: string }[] = [
  { key: "coverage", label: "Coverage" },
  { key: "depth", label: "Depth" },
  { key: "evidence", label: "Evidence" },
  { key: "calibration", label: "Calibration" },
  { key: "originality", label: "Originality" },
];
