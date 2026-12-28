/** Learning speed (docs/phases/M15.md): how long each pass of a primary paper takes, the trend across papers,
 * experiment milestones and experiments per path. The numbers and the trend rules come from the server
 * (services/speed.py); this file only types and formats them. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get } from "./api";
import { useSSE } from "./sse";

export type PassState = "done" | "current" | "open";
export interface PassTime {
  n: number;
  state: PassState;
  active_s: number;
  started_at: string | null;
  done_at: string | null;
  /** first slot → done; for the current pass, so far */
  elapsed_s: number | null;
  /** backfilled reading only: its answers were written where nothing was timed */
  partial: boolean;
  /** at least one slot (a done pass without one: "no time recorded") */
  recorded: boolean;
}
export interface PaperTime {
  active_s: number;
  elapsed_s: number | null;
  first_at: string | null;
  done_at: string | null;
  state: "done" | "in_progress";
  passes: PassTime[];
}
export interface SpeedPaper extends PaperTime {
  paper_id: number;
  title: string;
  short: string;
  current_pass: number | null;
}
export interface Measures {
  active_s: number;
  elapsed_s: number;
}
export interface TrendValue extends Measures {
  paper_id?: number;
  experiment_id?: string;
}
export interface Trend {
  values: TrendValue[];
  n: number;
  median: Measures | null;
  first3: Measures | null;
  latest3: Measures | null;
}
export type SegmentName = "coding_run" | "run_done" | "total";
export interface Segment {
  name: SegmentName;
  active_s: number | null;
  elapsed_s: number | null;
  open: boolean;
  /** started before every page was timed: its active time isn't whole */
  partial: boolean;
  /** Started coding was found at run time (edited outside the app) */
  approx: boolean;
  /** enters the trend */
  counts: boolean;
}
export type ExperimentState = "planned" | "running" | "done" | "dropped";
export interface Milestones {
  coding_at: string | null;
  coding_approx: boolean;
  first_run_at: string | null;
  first_run_kind: "run" | "cell" | null;
  done_at: string | null;
  status: ExperimentState;
  segments: Segment[];
  before_coding_s: number;
  not_recorded: ("coding" | "done")[];
  recording_from: string | null;
}
export interface SpeedExperiment extends Milestones {
  id: string;
  title: string;
}
export interface PathRow {
  path_id: string | null;
  title: string;
  done: number;
  running: number;
  papers_with: number | null;
  total_papers: number | null;
  weeks: number[];
}
export interface LearningSpeed {
  papers: SpeedPaper[];
  trend: (Trend & { pass: number | "e2e" })[];
  current: { paper_id: number; pass: number; active_s: number; started_at: string | null }[];
  experiments: {
    items: SpeedExperiment[];
    trend: (Trend & { segment: SegmentName })[];
    paths: { total_done: number; total_running: number; rows: PathRow[] };
  };
}
export interface PathExperiments {
  path_id: string;
  total_papers: number;
  papers_with: number;
  counts: Record<ExperimentState, number>;
  done_untimed: number;
  weeks: { start: string; done: number }[];
  compare: { this_week: number; last4: number; prev4: number };
  papers: { paper_id: number; node_id: string; finished: boolean; experiments: { id: string; title: string; state: ExperimentState; done_at: string | null }[] }[];
}

export const speed = {
  get: () => get<LearningSpeed>("/learning-speed"),
  path: (pathId: string) => get<PathExperiments>(`/paths/${pathId}/experiments`),
};

const SPEED_EVENTS = ["passes.changed", "steps.changed", "journal.changed", "path.changed"] as const;

/** Today's card: refetched on pass, step, experiment and path changes, and every minute while on screen
 * and the tab is visible (for "so far"). */
export function useLearningSpeed() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["learning-speed"], queryFn: speed.get, refetchInterval: 60_000 });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["learning-speed"] }), SPEED_EVENTS);
  return q;
}

const PATH_EXP_EVENTS = ["journal.changed", "path.changed", "steps.changed", "library.changed"] as const;

/** A path's experiments (the card's counts and the paper table's column, one query): experiments link, unlink,
 * change status or get deleted; nodes come and go. `enabled: false` on a draft (no column, no request). */
export function usePathExperiments(pathId: string, { enabled = true }: { enabled?: boolean } = {}) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["path-experiments", pathId], queryFn: () => speed.path(pathId), enabled });
  useSSE((ev) => {
    if (ev.type === "path.changed" && ev.path_id && ev.path_id !== pathId) return;
    void qc.invalidateQueries({ queryKey: ["path-experiments", pathId] });
  }, PATH_EXP_EVENTS);
  return q;
}

// ---- formatting (one function for every span on every screen) ------------------------------------------
const H = 3600;
const D = 86400;

/** Active time: under an hour in minutes ("28 min"), else hours to one decimal ("3.6 h"). Elapsed: under an
 * hour in minutes, under a day in hours ("17 h"), else days to one decimal ("3.1 days"). */
export function formatSpan(s: number, kind: "active" | "elapsed" = "active"): string {
  if (kind === "active") return s < H ? `${Math.round(s / 60)} min` : `${(s / H).toFixed(1)} h`;
  if (s < H) return `${Math.round(s / 60)} min`; // a pass finished within the hour: "0 h" would say nothing
  return s < D ? `${Math.round(s / H)} h` : `${(s / D).toFixed(1)} days`;
}

export type Measure = "active" | "elapsed";
export const measureOf = (m: Measure, v: Measures | TrendValue) => (m === "active" ? v.active_s : v.elapsed_s);

/** "25 Dec" (and "25 Dec, 12:38" with the time) in local time. */
export function shortDate(iso: string, withTime = false): string {
  const d = new Date(iso);
  const day = d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  return withTime ? `${day}, ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : day;
}
