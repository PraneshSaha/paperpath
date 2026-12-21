/** Implementation exercises: API client, types, live hooks and small pure helpers (docs/phases/M5.md W8). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { get, post, put } from "./api";
import { useSSE, type BusEvent } from "./sse";

const enc = encodeURIComponent;

export type LevelStatus = "authoring" | "needs_env" | "needs_data" | "validating" | "ready" | "failed";
export interface LevelSummary {
  level: 1 | 2 | 3;
  name: string;
  applies: boolean;
  can_open: boolean;
  points: number;
  state: { id: string; status: LevelStatus; title: string | null; passed: boolean; assisted: boolean; points: number } | null;
}
export interface ImplNode {
  node_id: string;
  path_id: string;
  paper_id: number;
  title: string;
  path_title: string;
  node_status: string;
  implementability: "full" | "partial" | "none";
  workspace_id: string | null;
  levels: LevelSummary[];
}
export interface ImplFile {
  path: string;
  content: string;
  level_file?: boolean;
  resettable?: boolean;
}
export interface Package {
  req: string;
  name: string;
  allowlisted: boolean;
  pinned: boolean;
}
export interface EnvState {
  hash: string;
  packages: Package[];
  status: "pending" | "installing" | "ready" | "failed";
  size_bytes: number | null;
  error: string | null;
  download_bytes?: number | null;
  uv?: boolean;
}
export interface TestResult {
  id: string;
  name: string;
  file: string;
  doc: string;
  outcome: "passed" | "failed" | "error" | "skipped" | "not run";
  duration: number;
  message: string;
  detail?: string;
}
export interface Run {
  id: string;
  workspace_id: string;
  level: number;
  status: "queued" | "provisioning" | "running" | "succeeded" | "failed" | "cancelled" | "timed_out";
  kind: "tests" | "train" | "validate";
  runner_id?: string;
  cost_actual?: number | null;
  cost_estimate?: number | null;
  price_per_hr?: number | null;
  deadman_deadline?: string | null;
  remote?: { kind: "ssh" | "runpod" | "modal"; host: string | null; pod_id: string | null; gpu: string | null; machine_name?: string | null; machine?: import("./runners").Machine | null; terminated: boolean } | null;
  result: { returncode?: number | null; seconds?: number; timed_out?: boolean; tests: TestResult[]; passed?: number; total?: number; error?: string } | null;
  created_at: string;
  log?: string[];
}
/** What a paid run's confirmation showed (RunPod or Modal); the server recomputes and refuses if it grew. */
export interface PaidConfirm {
  /** the machine the confirmation showed: what runs, and (for an experiment) saved on Start */
  machine?: import("./runners").Machine;
  gpu_id?: string;
  count?: number;
  cloud?: "SECURE" | "COMMUNITY" | null;
  budget: number;
  total: number;
  /** RunPod: keep the pod up this long after the run if PaperPath is closed (billed, M9c-1) */
  keep_minutes?: number;
  /** a notebook session's idle limit and deadline (M9b-2c) */
  session?: import("./runners").SessionLimits;
}
export interface DatasetEntry {
  name: string;
  adapter: string;
  task: string;
  samples: Record<string, number>;
  classes: string[];
  size_bytes: number;
  licence: string;
  gated: boolean;
  dev_only: boolean;
}
export interface Hint {
  kind: "hint" | "explain";
  n: number;
  test: string | null;
  text: string;
}
export interface Level {
  id: string;
  node_id: string;
  workspace_id: string;
  level: 1 | 2 | 3;
  name: string;
  status: LevelStatus;
  title: string | null;
  spec_md: string | null;
  checklist: string[];
  from_paper: { text: string; page: number } | null;
  files: ImplFile[];
  tests: ImplFile[];
  threshold: string | null;
  dataset: { name: string; adapter: string; reported_in?: string; suggested_samples?: number; entry: DatasetEntry | null } | null;
  subset: { id: string; split: string; n: number; classes: string[]; seed: number; n_samples: number } | null;
  env: EnvState | null;
  attempts: number;
  error: string | null;
  job: { id: string; status: string; stage?: string | null } | null;
  passed: boolean;
  assisted: boolean;
  solution_seen: boolean;
  points: number;
  points_awarded: number;
  timeout_s: number;
  hints: Hint[];
  hints_left: number;
  solution: ImplFile[] | null;
  runner: { id: string; kind: "local" | "ssh" | "runpod" | "modal"; name: string; host: string | null };
  last_run: Run | null;
  running: boolean;
}
export interface SubsetChoice {
  name: string;
  split: string;
  n: number;
  classes: string[];
  seed: number;
}
export interface Estimate {
  entry: DatasetEntry;
  params: SubsetChoice;
  download_bytes: number;
  subset_bytes: number;
  fraction: number;
  note: string;
}
export interface Compute {
  envs: { hash: string; packages: string[]; status: string; size_bytes: number | null; used_at: string | null; in_use: boolean }[];
  disk_bytes: number;
  envs_dir: string;
  uv: boolean;
  runners: { id: string; kind: string; name: string; is_default: boolean }[];
  device: string | null;
}

export const impl = {
  node: (nodeId: string) => get<ImplNode>(`/impl/node/${enc(nodeId)}`),
  open: (nodeId: string, level: number) => post<{ level_id: string; job_id: string | null }>(`/impl/node/${enc(nodeId)}/levels/${level}`),
  level: (id: string) => get<Level>(`/impl/levels/${enc(id)}`),
  retry: (id: string) => post<{ job_id: string }>(`/impl/levels/${enc(id)}/retry`),
  save: (id: string, path: string, content: string) => put<{ saved: string }>(`/impl/levels/${enc(id)}/files`, { path, content }),
  reset: (id: string, path: string) => post<{ path: string; content: string }>(`/impl/levels/${enc(id)}/files/reset`, { path }),
  run: (id: string, kind: "tests" | "train", confirm?: PaidConfirm) => post<{ run_id: string }>(`/impl/levels/${enc(id)}/run`, { kind, confirm }),
  getRun: (runId: string) => get<Run>(`/impl/runs/${enc(runId)}`),
  stop: (runId: string) => post<{ stopped: boolean }>(`/impl/runs/${enc(runId)}/stop`),
  hint: (id: string) => post<{ n: number; text: string }>(`/impl/levels/${enc(id)}/hint`),
  explain: (id: string, test: string) => post<{ test: string; text: string }>(`/impl/levels/${enc(id)}/explain`, { test }),
  solution: (id: string) => post<{ files: ImplFile[] }>(`/impl/levels/${enc(id)}/solution`),
  timeout: (id: string, seconds: number) => put<{ timeout_s: number }>(`/impl/levels/${enc(id)}/timeout`, { seconds }),
  env: (hash: string, estimate = false) => get<EnvState>(`/impl/envs/${enc(hash)}${estimate ? "?estimate=true" : ""}`),
  install: (hash: string) => post<{ status: string }>(`/impl/envs/${enc(hash)}/install`),
  stopInstall: (hash: string) => post<{ stopped: boolean }>(`/impl/envs/${enc(hash)}/stop`),
  datasets: () => get<{ datasets: DatasetEntry[] }>("/impl/datasets"),
  estimate: (c: SubsetChoice) => post<Estimate>("/impl/datasets/estimate", c),
  chooseSubset: (id: string, c: SubsetChoice) => post<{ status: string }>(`/impl/levels/${enc(id)}/dataset`, c),
  stopData: (id: string) => post<{ stopped: boolean }>(`/impl/levels/${enc(id)}/dataset/stop`),
  attach: (id: string, c: SubsetChoice & { folder: string }) => post<{ status: string }>(`/impl/levels/${enc(id)}/dataset/attach`, c),
  tb: (ws: string) => get<{ running: boolean; url: string | null; has_runs: boolean }>(`/tensorboard/${enc(ws)}`),
  tbStart: (ws: string) => post<{ running: boolean; url: string; has_runs: boolean }>(`/tensorboard/${enc(ws)}/start`),
  tbBeat: (ws: string) => post<{ running: boolean }>(`/tensorboard/${enc(ws)}/heartbeat`),
  tbStop: (ws: string) => post<{ stopped: boolean }>(`/tensorboard/${enc(ws)}/stop`),
  compute: () => get<Compute>("/compute"),
  clean: (days = 30) => post<{ removed: string[] }>("/compute/clean", { older_than_days: days }),
  testLocal: () => post<{ ok: boolean; device: string | null; message: string }>("/compute/test"),
};

const BUSY: LevelStatus[] = ["authoring", "validating"];

export function useImplNode(nodeId: string) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["impl", "node", nodeId], queryFn: () => impl.node(nodeId) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["impl", "node", nodeId] }), ["impl.changed"]);
  return q;
}

export function useLevel(levelId: string | null) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["impl", "level", levelId],
    queryFn: () => impl.level(levelId!),
    enabled: Boolean(levelId),
    // SSE is the signal; the poll only covers a missed event while the level is being written
    refetchInterval: (x) => (x.state.data && (BUSY.includes(x.state.data.status) || x.state.data.env?.status === "installing") ? 4000 : false),
  });
  useSSE(
    (e) => {
      if (e.type === "impl.changed" && e.level_id !== levelId && !e.run_id) return;
      if (e.type === "impl.env" && e.hash !== q.data?.env?.hash) return;
      if (e.type === "impl.data" && e.level_id !== levelId) return;
      void qc.invalidateQueries({ queryKey: ["impl", "level", levelId] });
    },
    ["impl.changed", "impl.env", "impl.data"],
  );
  return q;
}

/** Live console lines for a run, an env install or a dataset download, appended from `impl.log`. */
export function useLiveLog(match: { run_id?: string | null; env?: string | null; data?: string | null }, max = 2000) {
  const [lines, setLines] = useState<string[]>([]);
  const key = `${match.run_id ?? ""}|${match.env ?? ""}|${match.data ?? ""}`;
  const [seenKey, setSeenKey] = useState(key);
  if (seenKey !== key) {
    setSeenKey(key);
    setLines([]);
  }
  useSSE((e: BusEvent) => {
    const hit = (match.run_id && e.run_id === match.run_id) || (match.env && e.env === match.env) || (match.data && e.data === match.data);
    if (hit && Array.isArray(e.lines)) setLines((l) => appendLines(l, e.lines as string[], max));
  }, ["impl.log"]);
  return [lines, setLines] as const;
}

// ---- pure helpers (tested) ---------------------------------------------------------------------------
export function appendLines(prev: string[], next: string[], max = 2000): string[] {
  const all = prev.concat(next);
  return all.length > max ? all.slice(all.length - max) : all;
}

export function bytes(n: number | null | undefined): string {
  if (n == null) return "unknown";
  if (n === 0) return "0 MB";
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)} GB`;
  if (n >= 1e6) return `${Math.round(n / 1e6)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}

export interface RunSummary {
  passed: number;
  total: number;
  tone: "good" | "bad" | "warn" | "neutral";
  text: string;
}
export function summariseRun(r: Run | null): RunSummary | null {
  if (!r) return null;
  const tests = r.result?.tests ?? [];
  const passed = tests.filter((t) => t.outcome === "passed").length;
  const secs = r.result?.seconds != null ? ` · ${r.result.seconds.toFixed(1)} s` : "";
  if (r.status === "provisioning") return { passed, total: tests.length, tone: "neutral", text: "Starting the pod…" };
  if (r.status === "queued" || r.status === "running") return { passed, total: tests.length, tone: "neutral", text: r.kind === "train" ? "Training…" : "Running…" };
  if (r.status === "cancelled") return { passed, total: tests.length, tone: "warn", text: "Stopped" };
  if (r.status === "timed_out") return { passed, total: tests.length, tone: "bad", text: `Stopped at the time limit${secs}` };
  if (r.kind === "train") return { passed, total: 0, tone: r.status === "succeeded" ? "good" : "bad", text: (r.status === "succeeded" ? "Training finished" : "Training failed") + secs };
  if (!tests.length) return { passed: 0, total: 0, tone: "bad", text: r.result?.error ?? "No tests ran (an import or syntax error: see the console)" };
  return { passed, total: tests.length, tone: passed === tests.length ? "good" : "bad", text: `${passed} / ${tests.length} passing${secs}` };
}

export const STATUS_TEXT: Record<LevelStatus, string> = {
  authoring: "Writing the exercise…",
  validating: "Checking the tests against a reference solution…",
  needs_env: "Needs its Python environment",
  needs_data: "Needs a dataset subset",
  ready: "Ready",
  failed: "Couldn't write this level",
};

/** Which file tab to show after the file list changes: keep the current one if it still exists. */
export function pickFile(files: ImplFile[], current: string | null): string | null {
  if (current && files.some((f) => f.path === current)) return current;
  return files[0]?.path ?? null;
}
