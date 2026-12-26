/** Ask (M2): Explain popovers, threads, and the streamed answers that arrive as qa.* bus events. */
import { useSyncExternalStore } from "react";
import type { ReviewItem } from "./answerRefs";
import { del, get, patch, post } from "./api";
import { eventStream, type BusEvent } from "./sse";
import type { Rect } from "./library";

export interface Availability {
  ok: boolean;
  reason?: string;
  provider?: string;
  model?: string;
  vision: boolean;
}

export interface Ref {
  kind: "section" | "paper" | "concept";
  label: string;
  reason?: string;
  section_id?: string;
  page?: number;
  paper_id?: number;
  concept_id?: number;
  year?: number | null;
  arxiv_id?: string | null;
  in_library?: boolean;
}

export interface AskAnchor {
  page: number;
  rects?: Rect[];
  image_png_b64?: string;
  quote?: string;
}

export interface AskBody {
  paper_id: number;
  mode: "popover" | "thread";
  question?: string;
  thread_id?: string;
  anchor?: AskAnchor;
  /** "Discuss this pass" (M7): a new thread reviewing this pass of the learner's answers. */
  pass_review?: number;
  /** Whose pass 2 dimensions (else the paper's primary path). */
  path_id?: string;
  /** M14b: a reply in a pass review linked to one answer ("Replying about"): its question key, or "pass" */
  about?: string;
}

export interface ThreadSummary {
  id: string;
  title: string;
  annotation_id: string | null;
  page: number | null;
  rects: Rect[] | null;
  created_at: string;
  updated_at: string;
  answers: number;
}

export type Turn =
  /** `about`: the reply was linked to answer n ("2") or the whole pass ("pass"), M14b */
  | { role: "user"; text: string; quote: string | null; image: boolean; about: string | null }
  | { role: "assistant"; entry_id: string; text: string; refs: Ref[]; model: string | null; provider: string | null; at: string | null };

export interface Thread {
  id: string;
  paper_id: number;
  title: string;
  annotation_id: string | null;
  page: number | null;
  quote: string | null;
  /** A pass review's pass (1–5); null for other threads. */
  pass_no: number | null;
  /** M14: whose pass 2 dimensions (null for other passes, or a deleted path) */
  path_id: string | null;
  /** M14: the score the review started from (never changes); null for older reviews or one run without */
  pass_score_id: string | null;
  /** M14 §14.1.8: the numbered answers the reviewer's chips name (empty: markers are stripped) */
  review_items: ReviewItem[];
  turns: Turn[];
  running: string | null;
}

export const qa = {
  availability: () => get<Availability>("/qa/availability"),
  ask: (body: AskBody) => post<{ run_id: string; thread_id: string | null; provider?: string; model?: string }>("/qa/ask", body),
  cancel: (runId: string) => post<{ cancelled: boolean }>(`/qa/runs/${runId}/cancel`),
  toThread: (runId: string) => post<{ thread_id: string }>(`/qa/runs/${runId}/to-thread`),
  threads: (paperId: number) => get<ThreadSummary[]>(`/papers/${paperId}/threads`),
  thread: (id: string) => get<Thread>(`/threads/${id}`),
  rename: (id: string, title: string) => patch<{ ok: boolean }>(`/threads/${id}`, { title }),
  remove: (id: string) => del(`/threads/${id}`),
};

// ---- streamed runs ---------------------------------------------------------------------------------
export interface RunState {
  text: string;
  refs: Ref[];
  status: "streaming" | "done" | "cancelled" | "error";
  error?: string;
  model?: string;
  threadId?: string | null;
}

const EMPTY: RunState = { text: "", refs: [], status: "streaming" };
const runs = new Map<string, RunState>();
const listeners = new Set<() => void>();
let attached = false;

/** Fold one qa.* event into its run (exported for tests). */
export function applyRunEvent(e: BusEvent): void {
  const id = typeof e.run_id === "string" ? e.run_id : null;
  if (!id || !e.type.startsWith("qa.")) return;
  const r = runs.get(id) ?? EMPTY;
  let next: RunState = r;
  if (e.type === "qa.delta") next = { ...r, text: r.text + String(e.text ?? "") };
  else if (e.type === "qa.ref") next = { ...r, refs: [...r.refs, e.ref as Ref] };
  else if (e.type === "qa.done")
    next = {
      text: typeof e.text === "string" && e.text ? e.text : r.text,
      refs: (e.refs as Ref[] | undefined) ?? r.refs,
      status: e.cancelled ? "cancelled" : "done",
      model: e.model as string | undefined,
      threadId: (e.thread_id as string | null | undefined) ?? null,
    };
  else if (e.type === "qa.error") next = { ...r, status: "error", error: String(e.message ?? "The answer failed.") };
  runs.set(id, next);
  while (runs.size > 40) runs.delete(runs.keys().next().value as string); // keep recent runs only
  listeners.forEach((l) => l());
}

function attach(): void {
  if (attached) return;
  attached = true;
  // subscribe once at module level, so events that arrive before a component mounts aren't lost
  eventStream().subscribe(applyRunEvent);
}

/** The live state of one streamed answer (text so far, chips, done/cancelled/error). */
export function useRun(runId: string | null): RunState | null {
  attach();
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => (runId ? (runs.get(runId) ?? EMPTY) : null),
  );
}

/** Call before starting a run, so its events are captured from the first one. */
export function watchRuns(): void {
  attach();
}

export async function blobToBase64(b: Blob): Promise<string> {
  const buf = new Uint8Array(await b.arrayBuffer());
  let s = "";
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode(...buf.subarray(i, i + 0x8000));
  return btoa(s);
}
