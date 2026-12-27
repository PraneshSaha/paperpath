/** Paths API client, types and live-update hooks (docs/phases/M3.md W5). */
import type { PassDot, PrimaryState } from "./passes";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, get } from "./api";
import { useSSE } from "./sse";

export type Depth = "overview" | "standard" | "deep";
export type PathStatus = "queued" | "building" | "failed" | "draft" | "active";
export type Impl = "full" | "partial" | "theory";
export type NodeStatus = "locked" | "available" | "reading" | "done" | "needs_review" | "retake";
export type MasteryLevel = "unseen" | "weak" | "learning" | "mastered";
export type StepStatus = "pending" | "running" | "ok" | "error";

export interface Step {
  step: string;
  idx: number;
  status: StepStatus;
  detail: string;
}

export interface PathNode {
  id: string;
  paper_id: number;
  kind: "anchor" | "paper" | "frontier";
  stage: number;
  stage_title: string;
  order: number;
  spine: boolean;
  anchor: boolean;
  branch_of: string | null;
  why: string;
  focus: string;
  skip: string;
  bridge: string;
  reason: string;
  stage_pinned: boolean;
  scores: Partial<Record<ScoreKey, number>> & Record<string, number>;
  impl: Impl | null;
  impl_override: boolean;
  dataset: string;
  component: string;
  status: NodeStatus;
  title: string;
  year: number | null;
  venue: string | null;
  authors: string[];
  citations: number | null;
  source: string;
  arxiv_id: string | null;
  in_library: boolean;
  introduces: number[];
  builds_on: number[];
  unlock_hint: string | null;
  quiz: { id: string; status: "generating" | "ready" | "failed" | "submitted"; score: number | null } | null;
  /** M7: PaperPath suggests (a topic path's landmarks); only the learner makes a paper primary. */
  primary: PrimaryState;
  /** The five pass dots, for primary papers only. */
  passes: PassDot[] | null;
  /** M16: the paper's optional Reproduce goal, if set */
  reproduce: { status: "active" | "done" } | null;
  /** M8: a quiz taken on another path (or before a rebuild), not retaken here: "Passed on X (78%)". */
  carried: string | null;
}

export interface Concept {
  id: number;
  name: string;
  description: string;
  introduced_by: string[];
  used_by: string[];
  mastery: number | null;
  level: MasteryLevel;
}

export interface WhyNot {
  paper_id: number;
  title: string;
  year: number | null;
  score: number;
  scores: Record<string, number>;
  reason: string;
}

export type ScoreKey = "relevance" | "citations" | "influence" | "centrality" | "coverage";
export type Weights = Record<ScoreKey, number>;

/** The path's latest stage regeneration (queued, running, or how it ended in the last half hour). */
export interface Regen {
  job_id: string;
  stage: number;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  step: string;
  error: string;
  added: string[];
  waiting_for: string;
}

export interface Path {
  regen?: Regen | null;
  id: string;
  title: string;
  status: PathStatus;
  archived: boolean;
  require_pass: boolean | null;
  require_pass_effective: boolean;
  input_kind: "topic" | "papers" | "folder";
  built_from: string;
  depth: Depth;
  source: "s2" | "openalex" | null;
  model: string | null;
  error: string | null;
  job_id: string | null;
  created_at: string;
  updated_at: string;
  topic: { core_query?: string; aliases?: string[]; subtopics?: string[]; landmarks?: string[] };
  weights: Weights | null;
  steps: Step[];
  stages: { title: string; summary: string; approach?: string }[];
  nodes: PathNode[];
  edges: { src: string; dst: string; kind: "spine" | "branch" }[];
  citations: { src: string; dst: string }[];
  concepts: Concept[];
  concept_edges: { src: number; dst: number }[];
  why_not: WhyNot[];
  parent: { id: string; title: string; status: PathStatus } | null;
  extension_kind: "frontier" | "deeper" | "weak_concept" | "open_problem" | "question" | null;
  children: { id: string; title: string; status: PathStatus; extension_kind: string | null }[];
  /** M8: papers you'd read that this path builds on instead of repeating. */
  known: { paper_id: number; title: string; year: number | null; why: string; on_path: boolean }[];
  /** M8: a combine's parents (id null: deleted since) and the paths this one was combined into. */
  parents: { id: string | null; title: string }[];
  combined_into: { id: string; title: string; status: PathStatus }[];
  /** M8: the question this path was built toward. */
  question: { id: string; text: string; status: string } | null;
  op_status: "mining" | "ready" | "failed" | null;
}

export interface PathItem {
  id: string;
  title: string;
  status: PathStatus;
  built_from: string;
  created_at: string;
  updated_at: string;
  archived: boolean;
  source: string | null;
  spine: NodeStatus[];
  total: number;
  done: number;
  stages: number;
}

export type PathFilter = "all" | "active" | "draft" | "archived";

export interface Availability {
  ok: boolean;
  reason?: string;
  provider?: string;
  model?: string | null;
  subscription?: boolean;
}

export interface NewPathBody {
  kind: "topic" | "papers" | "folder";
  topic?: string;
  paper_ids?: number[];
  file_ids?: number[];
  folder?: string;
  recursive?: boolean;
  watch?: boolean;
  depth: Depth;
  branches: boolean;
  frontier_months: 12 | 24 | 36;
  recency?: Recency;
  from_year?: number | null;
  keep_foundations?: boolean;
  shape?: Shape;
}

export type Shape = "auto" | "story" | "map";

export type Recency = "classics" | "balanced" | "recent";

/** A From year the form can send: empty means none; otherwise a whole year from 1900 to next year. */
export function parseFromYear(raw: string, now = new Date()): { year: number | null; error?: string } {
  const t = raw.trim();
  if (!t) return { year: null };
  const y = Number(t);
  const max = now.getFullYear() + 1;
  if (!/^\d{4}$/.test(t) || y < 1900 || y > max) return { year: null, error: `A year from 1900 to ${max}` };
  return { year: y };
}

export interface Candidate {
  paper_id: number;
  title: string;
  year: number | null;
  score: number | null;
  reason: string;
  from: "pool" | "library";
}

export interface ConceptCardData {
  id: number;
  name: string;
  aliases: string[];
  description: string;
  papers: { introduces: ConceptPaper[]; uses: ConceptPaper[]; improves: ConceptPaper[] };
  prerequisites: { id: number; name: string }[];
  leads_to: { id: number; name: string }[];
  paths: { id: string; title: string }[];
  mastery: { value: number; n_obs: number; updated_at: string; level: MasteryLevel } | null;
}
export interface ConceptPaper {
  paper_id: number;
  title: string;
  year: number | null;
}

const enc = encodeURIComponent;

export const paths = {
  availability: () => get<Availability>("/paths/availability"),
  list: (status: PathFilter) => get<{ items: PathItem[]; counts: Record<PathFilter, number> }>(`/paths?status=${status}`),
  get: (id: string) => get<Path>(`/paths/${enc(id)}`),
  create: (body: NewPathBody) => api<{ id: string; job_id: string }>("/paths", { method: "POST", json: body }),
  retry: (id: string, fresh = false) => api<{ id: string; job_id: string }>(`/paths/${enc(id)}/retry${fresh ? "?fresh=true" : ""}`, { method: "POST" }),
  candidates: (id: string, q: string) => get<Candidate[]>(`/paths/${enc(id)}/candidates?q=${enc(q)}`),
  add: (id: string, body: { paper_id?: number; ident?: string }) =>
    api<{ node_id: string; paper_id: number }>(`/paths/${enc(id)}/nodes`, { method: "POST", json: body }),
  remove: (id: string, nodeId: string) => api<void>(`/paths/${enc(id)}/nodes/${enc(nodeId)}`, { method: "DELETE" }),
  patchNode: (id: string, nodeId: string, body: { stage?: number; implementability?: Impl }) =>
    api<{ ok: boolean }>(`/paths/${enc(id)}/nodes/${enc(nodeId)}`, { method: "PATCH", json: body }),
  regenerate: (id: string, stage: number) => api<{ job_id: string }>(`/paths/${enc(id)}/regenerate-stage`, { method: "POST", json: { stage } }),
  finalise: (id: string) => api<{ status: string; downloads: number }>(`/paths/${enc(id)}/finalise`, { method: "POST" }),
  patch: (id: string, body: { title?: string; archived?: boolean }) => api<{ ok: boolean }>(`/paths/${enc(id)}`, { method: "PATCH", json: body }),
  delete: (id: string) => api<void>(`/paths/${enc(id)}`, { method: "DELETE" }),
  concept: (id: number) => get<ConceptCardData>(`/concepts/${id}`),
  conceptByName: (name: string) => get<ConceptCardData>(`/concepts?name=${enc(name)}`),
};

export const PATH_EVENTS = ["path.step", "path.status", "path.changed"] as const;

/** A path, kept fresh by build-step and edit events. */
export function usePath(id: string) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["path", id], queryFn: () => paths.get(id) });
  useSSE((ev) => {
    if (ev.path_id !== id) return;
    if (ev.type === "path.step") {
      // patch the step in place (no refetch per step), then refetch once the build ends
      qc.setQueryData<Path>(["path", id], (p) => (p ? { ...p, status: p.status === "queued" ? "building" : p.status, steps: upsertStep(p.steps, ev as unknown as Step) } : p));
    } else {
      void qc.invalidateQueries({ queryKey: ["path", id] });
      void qc.invalidateQueries({ queryKey: ["paths"] });
    }
  }, PATH_EVENTS);
  // a review rating moves concept mastery, which colours the concept map
  useSSE(() => void qc.invalidateQueries({ queryKey: ["path", id] }), ["review.changed"]);
  // a stage regeneration: refetch as its job is picked up, steps on, and ends (job events carry no path id)
  const regenJob = q.data?.regen?.job_id;
  useSSE((ev) => {
    if ((regenJob && ev.job_id === regenJob) || (ev.type === "job.status" && ev.kind === "path_regenerate_stage")) {
      void qc.invalidateQueries({ queryKey: ["path", id] });
    }
  }, ["job.status", "job.progress"]);
  return q;
}

export function upsertStep(steps: Step[], ev: Step): Step[] {
  const s: Step = { step: ev.step, idx: ev.idx, status: ev.status, detail: ev.detail ?? "" };
  const out = steps.filter((x) => x.step !== s.step);
  out.push(s);
  return out.sort((a, b) => a.idx - b.idx);
}

export function usePathList(filter: PathFilter) {
  const qc = useQueryClient();
  useSSE(() => void qc.invalidateQueries({ queryKey: ["paths"] }), ["path.status", "path.changed"]);
  return useQuery({ queryKey: ["paths", filter], queryFn: () => paths.list(filter) });
}

export function usePathAvailability() {
  return useQuery({ queryKey: ["paths-availability"], queryFn: paths.availability, staleTime: 10_000 });
}

/** The build steps as the mock lists them; the server's step ids map onto these labels. */
export const STEP_LABELS: Record<string, string> = {
  intent: "Understand the topic",
  web: "Search the web",
  seeds: "Resolve seed papers",
  expand: "Expand citation graph",
  score: "Score candidates",
  select: "Select papers",
  concepts: "Build concept map",
  order: "Order into spine + branches",
  pedagogy: "Pedagogy pass",
  impl: "Tag implementability & datasets",
  done: "Draft ready",
};
export const STEP_ORDER = Object.keys(STEP_LABELS);

export const DEPTH_LABEL: Record<Depth, string> = { overview: "Quick", standard: "Standard", deep: "Deep" };

export const SCORE_ROWS: { key: ScoreKey; label: string }[] = [
  { key: "relevance", label: "Relevance" },
  { key: "citations", label: "Citations" },
  { key: "influence", label: "Influence" },
  { key: "centrality", label: "Centrality" },
  { key: "coverage", label: "Coverage" },
];

export const IMPL_LABEL: Record<Impl, string> = { full: "Implementable", partial: "Partly implementable", theory: "Theory only" };

/** Total score from the breakdown and weights (what the detail card shows). */
export function totalScore(scores: Record<string, number>, w: Weights | null): number {
  if (!w) return 0;
  return SCORE_ROWS.reduce((t, r) => t + (scores[r.key] ?? 0) * (w[r.key] ?? 0), 0);
}

export function statusLabel(s: PathStatus, archived = false): string {
  if (archived) return "archived";
  return { queued: "queued", building: "building", failed: "build failed", draft: "draft", active: "active" }[s];
}

export function nodeStatusLabel(n: PathNode, stages: Path["stages"]): string {
  if (n.status === "locked") return n.stage === 0 ? "draft" : `locked · unlocks after stage ${n.stage}${stages[n.stage - 1] ? "" : ""}`;
  return n.status;
}

export function fmtK(n: number | null | undefined): string {
  if (n == null) return "?";
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}k` : String(n);
}
