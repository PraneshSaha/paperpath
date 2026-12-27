/** Primary papers, the five passes and the question bank (docs/phases/M7.md): API, types, live hooks. */
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { del, download, get, patch, post, put } from "./api";
import type { AnswerSummary } from "./answers";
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
  /** M16: on a primary paper, Mark done needs code run in a pass 4 experiment */
  needs_code?: boolean;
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
  /** M14: the latest score per pass ("1"…"5"; pass 2 for this path) */
  scores: Record<string, ScoreSummary>;
  /** M14: whether a grader model is set up, and why not */
  grader: { ok: boolean; reason: string | null };
  /** M15: how long each pass took (null until the paper has a timed pass) */
  time: import("./speed").PaperTime | null;
  /** M16: pass 4's suggestions, experiments and (primary papers) whether code has run */
  pass4: Pass4;
}

// ---- pass 4: one core mechanism in code (docs/phases/M16.md) ----
/** When the learner's code first ran successfully: a notebook cell that finished ok, or a succeeded command run. */
export interface CodeRan {
  ok: boolean;
  at: string | null;
  how: "cell" | "run" | null;
}
export interface Pass4Experiment {
  id: string;
  title: string;
  status: import("./journal").ExperimentStatus;
  /** "pass4": linked as pass 4's; null: this paper's, with no purpose yet */
  purpose: "pass4" | null;
  code: CodeRan;
}
export interface Pass4 {
  suggestion: MechanismCard | null;
  experiments: Pass4Experiment[];
  /** whether an `impl` model can suggest */
  model: { ok: boolean; reason: string | null };
  /** primary papers only: code ran in a pass 4 experiment (Mark done needs it) */
  code?: CodeRan & { experiment_id: string | null };
}
export interface Mechanism {
  n: number;
  name: string;
  what: string;
  why: string;
  /** the learner's answers it builds on */
  from: { key: string; question: string }[];
  experiment: { data: string; setup: string; hours: number };
  done_when: string;
  /** 0-based; null when the quote wasn't found in the paper */
  page0: number | null;
  quote: string;
}
export interface MechanismCard {
  id: string;
  paper_id: number;
  status: "running" | "done" | "failed";
  error: string | null;
  candidates: Mechanism[];
  chosen_n: number | null;
  chosen_at: string | null;
  /** the pass 2/3 answers changed since */
  stale: boolean;
  /** there were no pass 2/3 answers to build on */
  paper_only: boolean;
  created_at: string;
}
/** What "Use this" writes (the server's mechanisms.fill_texts): the client's replace dialog shows it. */
export function fillTexts(m: Mechanism): Record<"p4.mechanism" | "p4.plan", string> {
  const e = m.experiment;
  return {
    "p4.mechanism": `${m.name}: ${m.what}\n\nWhy this one: `,
    "p4.plan": `${e.setup} Data: ${e.data}. About ${e.hours} hours.\n\nDone when: ${m.done_when}`,
  };
}
export const mechanisms = {
  suggest: (paperId: number, again: boolean, pathId?: string | null) =>
    post<{ suggestion_id: string; reused: boolean }>(`/papers/${paperId}/mechanisms`, { again, path_id: pathId ?? null }),
  get: (id: string, pathId?: string | null) => get<MechanismCard>(`/mechanisms/${enc(id)}${pathId ? `?path_id=${enc(pathId)}` : ""}`),
  /** n: null is Keep mine. 409 {current} when it would replace different text without `replace`. */
  choose: (id: string, n: number | null, replace = false) =>
    post<{ answers: Record<string, string>; strip: PassDot[] }>(`/mechanisms/${enc(id)}/choose`, { n, replace }),
  stop: (id: string) => post<{ ok: boolean }>(`/mechanisms/${enc(id)}/stop`),
};

// ---- pass scores (docs/phases/M14.md) ----
export type ScoreStatus = "running" | "done" | "failed";
/** A pass's score in brief: the PUT answer response and GET passes carry it. `score_id` and `status` are the
 * latest row's; `overall` and `stale` the latest *done* one's (M14b §14.6), so a running or failed re-score
 * keeps the last number on the badges. */
export interface ScoreSummary {
  score_id: string;
  /** out of 10, of the latest done score; null until one is done */
  overall: number | null;
  status: ScoreStatus;
  /** the answers changed since the latest done score */
  stale: boolean;
}
/** One point of a pass's trend (M14b §14.6): `break` = its questions differ from the point before. */
export interface TrendPoint {
  score_id: string;
  overall: number;
  created_at: string;
  break: boolean;
}
/** One point: `span` (the paper's own words) and `page` (0-based) only when verified; a wrong or missing point
 * never carries the paper's words. */
export interface ScorePoint {
  text: string;
  page?: number;
  span?: string;
  trimmed?: boolean;
}
export type QuestionKind = "paper" | "judgement" | "own";
export interface ScoredQuestion {
  n: number;
  key: string;
  question: string;
  kind: QuestionKind;
  answered: boolean;
  /** 0–4; null for an own answer */
  score: number | null;
  /** M16: unedited text filled from a mechanism suggestion: not scored as the learner's */
  from_suggestion?: boolean;
  anchor: string | null;
  right: ScorePoint[];
  wrong: ScorePoint[];
  missing: ScorePoint[];
}
export interface PassScoreCard {
  id: string;
  paper_id: number;
  pass_no: number;
  path_id: string | null;
  status: ScoreStatus;
  error: string | null;
  /** out of 10; null when nothing is scored (an all-own pass) */
  overall: number | null;
  answered: number;
  scored: number | null;
  total: number;
  title: string | null;
  questions: ScoredQuestion[];
  pass_missing: ScorePoint[];
  stale: boolean;
  /** its page chips point at an earlier version of the PDF */
  older_pdf: boolean;
  created_at: string;
  finished_at: string | null;
  /** M14b: the pass's last five done scores of different answers, oldest first */
  trend: TrendPoint[];
}
export interface Comparison {
  dimensions: Dimension[];
  rows: { paper_id: number; title: string; year: number | null; cells: Record<string, string> }[];
  status: DimsStatus;
  error: string | null;
}

export type ItemKind = "question" | "experiment";
/** The learner's own mark (M11). */
export type ItemStatus = "open" | "answered" | "dropped";
/** Where an item stands, derived from its mark, findings, experiments and path (M11 §11.2). */
export type ItemStage = "open" | "exploring" | "testing" | "answered" | "dropped";
export type Verdict = "supported" | "refuted" | "mixed" | "inconclusive";
export interface Finding {
  id: string;
  item: { id: string; text: string };
  verdict: Verdict;
  answers: boolean;
  body: string;
  experiment: { id: string; title: string; removed: boolean } | null;
  run_id: string | null;
  session_id: string | null;
  paper: { id: number; title: string } | null;
  metrics: Record<string, number> | null;
  /** an unedited AI draft */
  drafted: boolean;
  created_at: string;
  updated_at: string;
}
export interface ResearchItem {
  id: string;
  kind: ItemKind;
  text: string;
  status: ItemStatus;
  stage: ItemStage;
  notes: string;
  path: { id: string; title: string } | null;
  source: { paper_id: number | null; paper_title: string | null; key: string | null; label: string | null } | null;
  quote: string | null;
  papers: { id: number; title: string; year: number | null }[];
  created_at: string;
  updated_at: string;
  /** M8: the path built toward it. */
  child: { id: string; title: string; status: string } | null;
  /** M11: every experiment testing it, in the order it was put under test. */
  experiments: { id: string; title: string; status: string }[];
  /** M11: the learner's findings, oldest first. */
  findings: Finding[];
  /** M11-3: the finding it came out of ("New question from this"). */
  raised_by: { finding_id: string; verdict: Verdict; item: { id: string; text: string } } | null;
  /** M12: Find answers on this question (null until it's been searched) */
  answers?: AnswerSummary | null;
  /** M13: the passage it's pinned to (shared by every question noted there), its page, and whether a new
   * file version lost it */
  annotation_id: string | null;
  page0: number | null;
  pin_orphaned: boolean;
}
export interface ItemList {
  items: ResearchItem[];
  counts: Record<"all" | ItemStage, number>;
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
  /** M11-3: a question raised by a finding */
  parent_finding_id?: string | null;
  /** M13: pin it to the selected passage (0-based page, rects in PDF user space)… */
  anchor?: { page: number; rects: number[][] } | null;
  /** …or to a passage that already has questions ("Add another question") */
  annotation_id?: string | null;
}

/** M13: one question mark on the page: overlapping pins merged, keyed by the oldest pin. */
export interface QuestionGroup {
  group_id: string;
  page0: number;
  rects: number[][];
  quote: string | null;
  answered: boolean;
  items: { id: string; annotation_id: string; kind: ItemKind; text: string; stage: ItemStage }[];
}

/** The mutation key of every answer save of a paper: Discuss, Score again and Start an experiment wait for it. */
export const answerMutationKey = (paperId: number) => ["pass-answer", paperId];

/** Wait (up to 10 s) for any answer save of this paper to land: Discuss and Score again read saved answers. */
export async function answerSavesLanded(qc: QueryClient, paperId: number): Promise<void> {
  for (let i = 0; i < 100 && qc.isMutating({ mutationKey: answerMutationKey(paperId) }) > 0; i++) await new Promise((r) => setTimeout(r, 100));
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
  answer: (paperId: number, key: string, text: string, pathId?: string | null) =>
    put<{ ok: boolean; strip: PassDot[]; score: ScoreSummary | null }>(`/papers/${paperId}/passes/answers/${enc(key)}${pathId ? `?path_id=${enc(pathId)}` : ""}`, { text }),
  /** M14: Score again (or a first score). 409 with the reason when it can't. */
  score: (paperId: number, passNo: number, pathId?: string | null) =>
    post<{ score_id: string; reused: boolean }>(`/papers/${paperId}/passes/scores`, { pass_no: passNo, path_id: pathId ?? null }),
  scoreCard: (scoreId: string) => get<PassScoreCard>(`/pass-scores/${enc(scoreId)}`),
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
  list: (f: { stage?: ItemStage; kind?: ItemKind; path_id?: string; paper_id?: number } = {}) => {
    const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v != null && v !== "").map(([k, v]) => [k, String(v)]));
    return get<ItemList>(`/research-items${q.size ? `?${q}` : ""}`);
  },
  create: (body: NewItem) => post<{ id: string }>(`/research-items`, body),
  update: (id: string, body: Partial<Pick<ResearchItem, "text" | "status" | "kind" | "notes">>) => patch<{ ok: boolean }>(`/research-items/${enc(id)}`, body),
  remove: (id: string) => del(`/research-items/${enc(id)}`),
  linkPaper: (id: string, paperId: number) => put<{ ok: boolean }>(`/research-items/${enc(id)}/papers/${paperId}`, {}),
  unlinkPaper: (id: string, paperId: number) => del(`/research-items/${enc(id)}/papers/${paperId}`),
  fromOpenProblem: (problemId: string) => post<{ id: string }>(`/open-problems/${enc(problemId)}/to-bank`),
  get: (id: string) => get<ResearchItem & { discussions: { id: string; title: string; created_at: string }[] }>(`/research-items/${enc(id)}`),
  /** M13: the paper's question marks */
  pins: (paperId: number) => get<QuestionGroup[]>(`/papers/${paperId}/question-pins`),
  /** M13: pin older reader questions whose quote is found once (run when the reader opens) */
  placePins: (paperId: number) => post<{ placed: number; not_found: number }>(`/papers/${paperId}/question-pins/place`),
};

export interface NewFinding {
  item_ids: string[];
  verdict: Verdict;
  body: string;
  answers: boolean;
  experiment_id?: string | null;
  run_id?: string | null;
  session_id?: string | null;
  paper_id?: number | null;
  metrics?: Record<string, number> | null;
  drafted?: boolean;
}
export const VERDICTS: Verdict[] = ["supported", "refuted", "mixed", "inconclusive"];
/** Findings (M11): the learner's verdict and words on a question. */
export const findings = {
  create: (b: NewFinding) => post<{ ids: string[] }>("/findings", b),
  update: (id: string, b: Partial<Pick<NewFinding, "verdict" | "answers" | "body">>) => patch<{ ok: boolean }>(`/findings/${enc(id)}`, b),
  remove: (id: string) => del(`/findings/${enc(id)}`),
  /** "Draft from this run": text only; nothing is saved, and it never suggests a verdict. */
  draft: (runId: string, itemIds: string[]) => post<{ text: string }>(`/runs/${enc(runId)}/draft-finding`, { item_ids: itemIds }),
};

/** One paper's passes; refreshes when dimensions arrive or passes change elsewhere. */
/** `live`: the wide view refetches every minute while visible, so its pass times grow ("so far"). Answer boxes
 * keep what's typed (their text is their own state). */
export function usePaperPasses(paperId: number, pathId: string | null, live = false) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["passes", paperId, pathId], queryFn: () => passes.paper(paperId, pathId), refetchInterval: live ? 60_000 : false });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["passes", paperId] }), ["passes.changed"]);
  useSSE((ev) => {
    if (ev.paper_id === paperId) void qc.invalidateQueries({ queryKey: ["passes", paperId] }); // pass 4's suggestions (M16)
  }, ["mechanisms.changed"]);
  return q;
}

/** One score, live: refreshes when a score changes (passes.changed carries score_id and status). */
export function usePassScore(scoreId: string | null | undefined) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["pass-score", scoreId], queryFn: () => passes.scoreCard(scoreId!), enabled: !!scoreId });
  useSSE((ev) => {
    if (!ev.score_id || ev.score_id === scoreId) void qc.invalidateQueries({ queryKey: ["pass-score", scoreId] });
  }, ["passes.changed"]);
  return q;
}

export function useComparison(pathId: string, enabled = true) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["comparison", pathId], queryFn: () => passes.comparison(pathId), enabled });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["comparison", pathId] }), ["passes.changed"]);
  return q;
}
