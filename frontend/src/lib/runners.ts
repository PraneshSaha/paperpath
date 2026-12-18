/** Runners (docs/phases/M6.md §1.1–1.3, M9a.md §9.3): SSH hosts, RunPod and Modal settings, the runner an
 * exercise uses, the paid-run confirmation and the list of every run. API keys and tokens are write-only. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, get, patch, post, put } from "./api";
import type { PaidConfirm } from "./impl";
import { useSSE } from "./sse";

const enc = encodeURIComponent;

export type RunnerKind = "local" | "ssh" | "runpod" | "modal";
export type Provider = "runpod" | "modal";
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
    last_sweep?: Sweep | null;
  };
}
export interface Sweep {
  checked: boolean;
  at?: string;
  error?: string;
  terminated: { id: string; name: string; status?: string }[];
  others?: { id: string; name: string }[];
}
export interface ModalGpu {
  id: string;
  name: string;
  rate_hr: number;
}
export interface ModalSettings {
  enabled: boolean;
  has_token: boolean;
  token_hint: string | null;
  workspace: string | null;
  gpu: string;
  budget: number;
  monthly_cap: number;
  month: string;
  month_spent: number;
  gpus: ModalGpu[];
  rates_as_of: string;
  last_test: TestOutcome | null;
  last_sweep: Sweep | null;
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
/** The paid-run confirmation's numbers (one shape for RunPod and Modal). */
export interface PaidEstimate {
  provider: Provider;
  gpu_id: string;
  gpu_name: string;
  count: number;
  cloud: "SECURE" | "COMMUNITY" | null;
  /** Modal: per second; with rates_as_of and the run's own limit */
  rate_s?: number;
  rates_as_of?: string;
  run_minutes?: number;
  price_per_hr: number;
  max_minutes: number;
  total: number;
  budget: number;
  month_spent: number;
  monthly_cap: number;
  ok: boolean;
  reason: string | null;
  gpus: (Gpu | ModalGpu)[];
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
  list: () => get<{ runners: Runner[]; runpod: RunpodSettings; modal: ModalSettings }>("/runners"),
  addSsh: (b: SshIn) => post<Runner>("/runners/ssh", b),
  update: (id: string, b: Partial<SshIn>) => patch<Runner>(`/runners/${enc(id)}`, b),
  remove: (id: string) => api<{ result: "deleted" | "archived" }>(`/runners/${enc(id)}`, { method: "DELETE" }),
  makeDefault: (id: string) => post<{ ok: boolean }>(`/runners/${enc(id)}/default`),
  test: (id: string) => post<TestOutcome>(`/runners/${enc(id)}/test`),
  saveRunpod: (b: Partial<RunpodSettings> & { api_key?: string }) => put<RunpodSettings>("/runners/runpod", b),
  gpus: () => get<{ gpus: Gpu[] }>("/runners/runpod/gpus"),
  saveModal: (b: { token_id?: string; token_secret?: string; gpu?: string; budget?: number; monthly_cap?: number }) => put<ModalSettings>("/runners/modal", b),
  sweep: (provider: Provider = "runpod") => post<Sweep>(`/runners/${provider}/sweep`),
  choose: (levelId: string, runnerId: string | null) =>
    put<{ id: string; kind: RunnerKind; name: string; host: string | null }>(`/impl/levels/${enc(levelId)}/runner`, { runner_id: runnerId }),
  /** for a level or an experiment, on either paid provider */
  estimate: (owner: Owner, provider: Provider, b: Partial<PaidConfirm> = {}) => post<PaidEstimate>("/runs/estimate", { owner, provider, ...b }),
  runs: () => get<{ runs: RunItem[]; month_spent: number; spent: Record<string, number> }>("/runs"),
};

export interface Owner {
  kind: "level" | "experiment";
  id: string;
}

export const PROVIDER_NAME: Record<Provider, string> = { runpod: "RunPod", modal: "Modal" };
export const isPaid = (k: RunnerKind | null | undefined): k is Provider => k === "runpod" || k === "modal";

export function useRunners() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["runners"], queryFn: runners.list });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["runners"] }), ["compute.changed"]);
  return q;
}

export function money(usd: number | null | undefined): string {
  if (usd == null) return "—";
  return usd > 0 && usd < 0.005 ? "<$0.01" : `$${usd.toFixed(2)}`; // a Modal run of seconds isn't free
}

/** "12 min" / "1 h 40 min" */
export function minutes(m: number): string {
  if (m < 60) return `${Math.round(m)} min`;
  const h = Math.floor(m / 60);
  const r = Math.round(m - h * 60);
  return r ? `${h} h ${r} min` : `${h} h`;
}

export function runnerLabel(r: { kind: RunnerKind; name: string }): string {
  return r.kind === "local" ? "Local" : isPaid(r.kind) ? PROVIDER_NAME[r.kind] : r.name;
}
