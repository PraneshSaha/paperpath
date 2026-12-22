/** Find answers (docs/phases/M12.md): papers that may already answer a question. A search runs in the
 * background; `answers.changed` says when it moves on, and every view of it refreshes. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, patch, post } from "./api";
import { useSSE } from "./sse";

const enc = encodeURIComponent;

export type Likely = "may_answer" | "related" | "unlikely";
export type Ranked = "ai" | "similarity" | "ai_failed";

export interface AnswerSearch {
  status: "running" | "done" | "failed";
  stage: string | null;
  attempt_at: string;
  ok_at: string | null;
  ranked: Ranked | null;
  wider: boolean;
  seeds: { paper_id: number; title: string; found: boolean }[];
  error: string | null;
}

export interface Candidate {
  id: string;
  title: string;
  authors: string[];
  n_authors: number;
  year: number | null;
  venue: string | null;
  citations: number | null;
  doi: string | null;
  has_abstract: boolean;
  origin: "follow_up" | "wider";
  cites: { paper_id: number; title: string } | null;
  similarity: number | null;
  likely: Likely | null;
  why: string | null;
  /** a sentence of the abstract, verified: the abstract's own words */
  evidence: string | null;
  screened: boolean;
  /** set by Read now */
  paper_id: number | null;
  in_library: boolean;
  pdf: boolean;
  dismissed: boolean;
}

export interface Answers {
  question: { id: string; text: string };
  search: AnswerSearch | null;
  candidates: Candidate[];
  dismissed: number;
}

/** On the question's card. */
export interface AnswerSummary {
  status: AnswerSearch["status"];
  count: number;
  likely: number;
  ok_at: string | null;
}

export const answers = {
  get: (itemId: string, includeDismissed = false) => get<Answers>(`/research-items/${enc(itemId)}/answers${includeDismissed ? "?include_dismissed=true" : ""}`),
  search: (itemId: string, wider = false) => post<{ ok: boolean }>(`/research-items/${enc(itemId)}/answers/search`, { wider }),
  rank: (itemId: string) => post<{ ok: boolean }>(`/research-items/${enc(itemId)}/answers/rank`),
  dismiss: (cid: string, dismissed: boolean) => patch<{ ok: boolean }>(`/answer-candidates/${enc(cid)}`, { dismissed }),
  read: (cid: string) => post<{ paper_id: number; job_id: string | null }>(`/answer-candidates/${enc(cid)}/read`),
};

/** One question's search and list; refreshes on `answers.changed` (the board's cards with it). */
export function useAnswers(itemId: string | null, includeDismissed = false) {
  const qc = useQueryClient();
  useSSE(
    (e) => {
      if (!itemId || e.item_id !== itemId) return;
      void qc.invalidateQueries({ queryKey: ["answers", itemId] });
      if (e.status !== "running") void qc.invalidateQueries({ queryKey: ["bank"] });
    },
    ["answers.changed"],
  );
  return useQuery({ queryKey: ["answers", itemId, includeDismissed], queryFn: () => answers.get(itemId as string, includeDismissed), enabled: Boolean(itemId) });
}

export const LIKELY_LABEL: Record<Likely, string> = { may_answer: "may answer it", related: "related", unlikely: "unlikely" };

/** "M. Okafor, L. Brandt et al." */
export function authorsShort(c: Pick<Candidate, "authors" | "n_authors">): string {
  const a = c.authors.slice(0, 2).join(", ");
  return c.n_authors > 2 ? `${a} et al.` : a;
}

/** The seed's short name ("GridPool" from "GridPool: Regional Pooling…"). */
export const shortTitle = (t: string) => {
  const head = t.split(":")[0].trim();
  return head.length >= 4 && head.length < t.length ? head : t.length > 48 ? `${t.slice(0, 47)}…` : t;
};
