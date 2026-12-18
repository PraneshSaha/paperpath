/** Runners (docs/phases/M6.md §1.1–1.3): SSH hosts, RunPod settings, the runner an exercise uses, the
 * RunPod cost confirmation and the list of every run. The RunPod API key is write-only. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, get, patch, post, put } from "./api";
import type { RunpodConfirm } from "./impl";
import { useSSE } from "./sse";

const enc = encodeURIComponent;

export type RunnerKind = "local" | "ssh" | "runpod";
export interface TestOutcome {
  ok: boolean;
  message: string;
  at?: string;
  info?: { os?: string; python?: string; uv?: string; gpus?: string[]; free_kb?: string };
}
export interface Runner {
  id: string;
  kind: RunnerKind;
  name: string;
  is_default: boolean;
  is_archived: boolean;
  has_key?: boolean;
  config: {
    host?: string;
    user?: string | null;
    port?: number | null;
    key_path?: string | null;
    remote_dir?: string;
    last_test?: TestOutcome | null;
    last_sweep?: { checked: boolean; at?: string; terminated: { id: string; name: string; status?: string }[] } | null;
  };
}
export interface Gpu {
  id: string;
  name: string;
  memory: number | null;
  secure: number | null;
  community: number | null;
  availability?: string | null;
}
export interface RunpodSettings {
  enabled: boolean;
  has_key: boolean;
  key_hint: string | null;
  gpu_id: string;
  count: number;
  cloud: "SECURE" | "COMMUNITY";
  budget: number;
  monthly_cap: number;
  month: string;
  month_spent: number;
}
export interface RunpodEstimate {
  gpu_id: string;
  gpu_name: string;
  count: number;
  cloud: "SECURE" | "COMMUNITY";
  price_per_hr: number;
  max_minutes: number;
  total: number;
  budget: number;
  month_spent: number;
  monthly_cap: number;
  ok: boolean;
  reason: string | null;
  gpus: Gpu[];
}
export interface SshIn {
  name?: string;
  host: string;
  user?: string;
  port?: number | null;
  key_path?: string;
  remote_dir?: string;
}
export interface RunItem {
  id: string;
  kind: "tests" | "train" | "command";
  status: string;
  /** Exercise runs: the level; experiment runs (M9a): null, with `experiment` set. */
  level: number | null;
  level_title: string | null;
  paper_title: string | null;
  node_id: string | null;
  path_id: string | null;
  experiment: { id: string; title: string } | null;
  runner: string | null;
  runner_kind: RunnerKind | null;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  seconds: number | null;
  passed: number | null;
  total: number | null;
  cost_actual: number | null;
  cost_estimate: number | null;
  remote: { kind: string; host: string | null; pod_id: string | null; gpu: string | null; terminated: boolean } | null;
}

export const runners = {
  list: () => get<{ runners: Runner[]; runpod: RunpodSettings }>("/runners"),
  addSsh: (b: SshIn) => post<Runner>("/runners/ssh", b),
  update: (id: string, b: Partial<SshIn>) => patch<Runner>(`/runners/${enc(id)}`, b),
  remove: (id: string) => api<{ result: "deleted" | "archived" }>(`/runners/${enc(id)}`, { method: "DELETE" }),
  makeDefault: (id: string) => post<{ ok: boolean }>(`/runners/${enc(id)}/default`),
  test: (id: string) => post<TestOutcome>(`/runners/${enc(id)}/test`),
  saveRunpod: (b: Partial<RunpodSettings> & { api_key?: string }) => put<RunpodSettings>("/runners/runpod", b),
  gpus: () => get<{ gpus: Gpu[] }>("/runners/runpod/gpus"),
  sweep: () => post<{ checked: boolean; terminated: { id: string; name: string }[]; error?: string }>("/runners/runpod/sweep"),
  choose: (levelId: string, runnerId: string | null) =>
    put<{ id: string; kind: RunnerKind; name: string; host: string | null }>(`/impl/levels/${enc(levelId)}/runner`, { runner_id: runnerId }),
  estimate: (levelId: string, b: Partial<RunpodConfirm> = {}) => post<RunpodEstimate>(`/impl/levels/${enc(levelId)}/runpod-estimate`, b),
  runs: () => get<{ runs: RunItem[]; month_spent: number; spent: Record<string, number> }>("/runs"),
};

export function useRunners() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["runners"], queryFn: runners.list });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["runners"] }), ["compute.changed"]);
  return q;
}

export function money(usd: number | null | undefined): string {
  return usd == null ? "—" : `$${usd.toFixed(2)}`;
}

/** "12 min" / "1 h 40 min" */
export function minutes(m: number): string {
  if (m < 60) return `${Math.round(m)} min`;
  const h = Math.floor(m / 60);
  const r = Math.round(m - h * 60);
  return r ? `${h} h ${r} min` : `${h} h`;
}

export function runnerLabel(r: { kind: RunnerKind; name: string }): string {
  return r.kind === "local" ? "Local" : r.kind === "runpod" ? "RunPod" : r.name;
}
