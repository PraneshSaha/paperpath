/** Quizzes, review, streak and Today: API client, types and live hooks (docs/phases/M4.md W5). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, get, post, put } from "./api";
import { useSSE } from "./sse";

const enc = encodeURIComponent;

// ---- quiz -----------------------------------------------------------------------------------------
export type QuizStatus = "none" | "generating" | "ready" | "failed" | "submitted";
export interface QuizResult {
  response: string;
  score: number;
  feedback: string;
  misconception: string | null;
}
export interface QuizQuestion {
  id: string;
  n: number;
  kind: "mcq" | "short";
  prompt: string;
  options: string[];
  page: number;
  concept: { id: number; name: string } | null;
  response: string;
  // after submit only
  correct?: number | null;
  answer?: string;
  rubric?: string;
  result?: QuizResult | null;
}
export interface QuizNode {
  id: string;
  status: string;
  path_id: string;
  path_title: string;
  paper_id: number;
  title: string;
  spine: boolean;
}
export interface Quiz {
  id: string | null;
  status: QuizStatus;
  error?: string | null;
  score?: number | null;
  passed?: boolean;
  pass_mark: number;
  attempt?: number;
  attempts?: number;
  node: QuizNode;
  require_pass: boolean;
  next?: { id: string; status: string; title: string; paper_id: number } | null;
  questions: QuizQuestion[];
  /** Why it can't be taken yet: a primary paper's passes come first (M10a). Questions are withheld. */
  locked?: string | null;
  cards_added?: number;
  points?: number;
}

export const quiz = {
  forNode: (nodeId: string) => get<Quiz>(`/quiz/node/${enc(nodeId)}`),
  start: (nodeId: string) => post<Quiz>(`/quiz/paper/${enc(nodeId)}`),
  get: (id: string) => get<Quiz>(`/quiz/${enc(id)}`),
  answer: (id: string, question_id: string, response: string) => api<void>(`/quiz/${enc(id)}/answer`, { method: "POST", json: { question_id, response } }),
  submit: (id: string, answers: Record<string, string>) => post<Quiz>(`/quiz/${enc(id)}/submit`, { answers }),
  retake: (id: string) => post<Quiz>(`/quiz/${enc(id)}/retake`),
  requirePass: (pathId: string, value: boolean | null) => put<{ require_pass: boolean | null; effective: boolean }>(`/paths/${enc(pathId)}/require-pass`, { value }),
};

/** The node's current quiz, refetched when it changes (written, failed, submitted, retaken). */
export function useNodeQuiz(nodeId: string) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["quiz", nodeId],
    queryFn: () => quiz.forNode(nodeId),
    // SSE is the signal; the poll only covers a missed event (e.g. a reconnect while the quiz was written)
    refetchInterval: (x) => (x.state.data?.status === "generating" ? 4000 : false),
  });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["quiz", nodeId] }), ["quiz.changed"]);
  return q;
}

// ---- review ---------------------------------------------------------------------------------------
export type Rating = "again" | "hard" | "good" | "easy";
export const RATINGS: readonly Rating[] = ["again", "hard", "good", "easy"];
export interface CardSource {
  label: string;
  paper_id: number | null;
  paper_title: string | null;
  page: number | null;
  concept: { id: number; name: string } | null;
}
export interface ReviewCard {
  id: string;
  front: string;
  kind: "quiz" | "highlight" | "manual";
  source: CardSource;
}
export interface Due {
  count: number;
  cards: ReviewCard[];
  next_due: string | null;
  total: number;
}
export interface Check {
  back: string;
  has_back: boolean;
  score: number | null;
  graded: boolean;
  feedback: string;
  suggested: Rating | null;
  intervals: Record<Rating, string>;
}

export const review = {
  due: () => get<Due>("/review/due"),
  count: () => get<{ due: number }>("/review/count"),
  check: (id: string, answer: string) => post<Check>(`/review/${enc(id)}/check`, { answer }),
  rate: (id: string, rating: Rating, response: string, grade: number | null) =>
    post<{ due_at: string; interval: string; points: number; remaining: number }>(`/review/${enc(id)}/rate`, { rating, response, grade }),
  add: (annotation_id: string) => post<{ id: string | null; created: boolean }>("/review/cards", { annotation_id }),
};

export function useReviewCount() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["review", "count"], queryFn: review.count });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["review"] }), ["review.changed"]);
  return q.data?.due ?? 0;
}

// ---- streak / Today -------------------------------------------------------------------------------
export interface LegendItem {
  kind: "read" | "review" | "quiz" | "note" | "path" | "impl";
  label: string;
  points: number | null;
}
export interface Why {
  rule: "onboarding" | "grow" | "plateau" | "ease_off";
  goal: number;
  floor: number;
  ceiling: number;
  prev_goal: number;
  median?: number;
  grown?: number;
  cap?: number;
  active_days?: number;
  met_of_14?: number;
}
export interface HeatDay {
  day: string;
  points: number;
  goal: number;
  level: 0 | 1 | 2 | 3 | 4 | "f";
}
export interface Heatmap {
  days: HeatDay[];
  avg_points: number;
  active_days: number;
  goal_trend: { day: string; goal: number }[];
}
export interface Streak {
  current: number;
  longest: number;
  freezes: number;
  freeze_max: number;
  next_freeze_in: number | null;
}
export interface TodayPathNode {
  id: string;
  paper_id: number;
  status: string;
  spine: boolean;
  title: string;
  short: string;
  year: number | null;
  page: number | null;
  pages: number | null;
  notes: number;
  threads: number;
  quiz: { status: QuizStatus; id: string | null } | null;
}
export interface TodayPath {
  id: string;
  title: string;
  done: number;
  total: number;
  spine: { id: string; status: string; title: string }[];
  now: TodayPathNode | null;
  up_next: string | null;
  concepts: { mastered: number; total: number };
}
/** A paper you've been reading (Now reading in the sidebar), newest activity first. */
export interface ReadingPaper {
  paper_id: number;
  node_id: string | null;
  title: string;
  short: string;
  year: number | null;
  page: number | null;
  pages: number | null;
  last_read_at: string | null;
  quiz: QuizStatus | null;
}
export interface Today {
  day: string;
  points: number;
  goal: number;
  met: boolean;
  to_go: number;
  legend: LegendItem[];
  why: Why;
  why_text: string;
  streak: Streak;
  heatmap: Heatmap;
  path: TodayPath | null;
  reading: ReadingPaper[];
  other_paths: { id: string; title: string; status: string; done: number; total: number }[];
  due: {
    review: number;
    quizzes: { node_id: string; path_id: string; title: string; status: QuizStatus; quiz_id: string }[];
    retakes: { node_id: string; path_id: string; title: string; status: string }[];
  };
  research: ResearchDay;
}

/** The research day checklist (docs/phases/M10b.md): ticked only by work done in the app. */
export type ResearchItemId = "built" | "uncertainty" | "experiment" | "learned" | "next";
export interface ResearchLink {
  to: "experiment" | "level" | "discussion" | "item" | "entry" | "paper" | "path";
  id: string | number;
}
export interface ResearchItem {
  id: ResearchItemId;
  label: string;
  ticked: boolean;
  source: string | null;
  text: string | null;
  link: ResearchLink | null;
  at: string | null;
  writable: boolean;
}
export interface ResearchDay {
  on: boolean;
  done: number;
  points: number;
  max: number;
  items: ResearchItem[];
  experiment: { id: string; title: string } | null;
}

export interface HabitSettings {
  daily_goal_floor: number;
  daily_goal_ceiling: number;
  day_rollover_hour: number;
  require_quiz_pass: boolean;
  reminder_enabled: boolean;
  reminder_time: string;
  research_checklist: boolean;
}

export const habit = {
  today: () => get<Today>("/today"),
  settings: () => get<HabitSettings>("/settings/habit"),
  save: (s: HabitSettings) => put<HabitSettings>("/settings/habit", s),
  writeResearch: (item: ResearchItemId, text: string) =>
    post<{ id: string; research: ResearchDay }>(`/today/research/${item}`, { text }),
};

const HABIT_EVENTS = ["habit.changed", "review.changed", "quiz.changed", "path.changed", "path.status"] as const;

export function useToday() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["today"], queryFn: habit.today });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["today"] }), HABIT_EVENTS);
  return q;
}

// ---- pure helpers (unit-tested) -------------------------------------------------------------------
/** Arc length for a progress ring of radius r at value/goal (capped at a full circle). */
export function ringDash(value: number, goal: number, r: number): [number, number] {
  const c = 2 * Math.PI * r;
  const p = goal > 0 ? Math.min(1, Math.max(0, value / goal)) : 0;
  return [c * p, c];
}

/** Heatmap cells in week columns (Sunday on top), padded at the start so the first column is a full week. */
export function heatColumns(days: HeatDay[]): (HeatDay | null)[][] {
  if (!days.length) return [];
  const first = new Date(`${days[0].day}T12:00:00`).getDay();
  const cells: (HeatDay | null)[] = [...Array<null>(first).fill(null), ...days];
  const cols: (HeatDay | null)[][] = [];
  for (let i = 0; i < cells.length; i += 7) cols.push(cells.slice(i, i + 7));
  return cols;
}

/** Sparkline path for a series, scaled into w×h with 2px padding. */
export function sparkPath(values: number[], w: number, h: number): string {
  if (values.length < 2) return "";
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  return values
    .map((v, i) => {
      const x = 2 + (i * (w - 4)) / (values.length - 1);
      const y = h - 2 - ((v - lo) * (h - 4)) / span;
      return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

export const NODE_STATUS_LABEL: Record<string, string> = {
  locked: "locked",
  available: "open",
  reading: "reading",
  done: "done",
  needs_review: "needs review",
  retake: "retake needed",
};

/** A path node's status as a pill tone (the List view, the detail card, the Experiments card). */
export function nodeTone(st: string): "acc" | "good" | "warn" | "neutral" {
  return st === "available" || st === "reading" ? "acc" : st === "done" ? "good" : st === "needs_review" || st === "retake" ? "warn" : "neutral";
}

/** Whether the reminder should fire now: enabled, past the time today, not shown today, goal not met. */
export function reminderDue(s: Pick<HabitSettings, "reminder_enabled" | "reminder_time">, now: Date, met: boolean, lastShown: string | null): boolean {
  if (!s.reminder_enabled || met) return false;
  const [h, m] = s.reminder_time.split(":").map(Number);
  const at = new Date(now);
  at.setHours(h, m, 0, 0);
  return now >= at && lastShown !== localDay(now);
}

export function localDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** The sidebar's Now reading list: papers read lately; with none, the current path's next paper. */
export function nowReading(t: Pick<Today, "reading" | "path"> | undefined): ReadingPaper[] {
  if (!t) return [];
  if (t.reading?.length) return t.reading;
  const n = t.path?.now;
  if (!n) return [];
  return [{ paper_id: n.paper_id, node_id: n.id, title: n.title, short: n.short, year: n.year, page: n.page,
            pages: n.pages, last_read_at: null, quiz: n.quiz?.status ?? null }]; // prettier-ignore
}

/** A row's second line: "quiz ready", "p.3 of 13 · today", or "start reading". */
export function readingSub(r: ReadingPaper, day: (iso: string) => string): string {
  if (r.quiz === "ready") return "quiz ready";
  if (r.page && r.pages) return `p.${r.page} of ${r.pages}` + (r.last_read_at ? ` · ${day(r.last_read_at).replace(/^(Today|Yesterday)$/, (w) => w.toLowerCase())}` : "");
  return "start reading";
}
