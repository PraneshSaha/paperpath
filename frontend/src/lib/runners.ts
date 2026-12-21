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
  /** GPU memory, GB (0 for CPU only) */
  memory_gb: number;
  /** the GPU alone; CPU and memory are priced by the machine */
  rate_hr: number;
}
/** What a paid run uses (docs/phases/M9a.md §9.10.2). An experiment keeps one per provider. */
export interface ModalMachine {
  gpu: string;
  cpu: number;
  memory_gib: number;
}
export type RunpodMachine =
  | { kind: "gpu"; gpu_id: string; count: number; cloud: "SECURE" | "COMMUNITY" }
  | { kind: "cpu"; cpu_id: string; vcpu: number };
export type Machine = ModalMachine | RunpodMachine;
export interface CpuType {
  id: string;
  name: string;
  group: string | null;
  vcpu_min: number;
  vcpu_max: number;
  ram_gb_per_vcpu: number | null;
  max_disk_gb_per_vcpu: number | null;
  price_per_vcpu: number | null;
  availability: string | null;
}
/** A machine priced, with what can be chosen (the picker's numbers; the server computes them). */
export interface MachineQuote {
  provider: Provider;
  machine: Machine;
  machine_name: string;
  price_per_hr: number;
  reason: string | null;
  /** Modal: the split, and what the sandbox reserves */
  gpu_hr?: number;
  rest_hr?: number;
  least_hr?: number;
  request?: { cpu: number; memory_gib: number };
  gpus: (Gpu | ModalGpu)[];
  cores?: number[];
  memory?: number[];
  cpus?: CpuType[];
  vcpus?: number[];
  rates_as_of?: string;
  /** the provider's default from Compute (the quote route only) */
  default?: Machine;
}
export interface ModalSettings {
  enabled: boolean;
  has_token: boolean;
  token_hint: string | null;
  workspace: string | null;
  gpu: string;
  cpu: number;
  memory_gib: number;
  machine: ModalMachine;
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
  max_secure?: number | null;
  max_community?: number | null;
}
export interface RunpodSettings {
  enabled: boolean;
  has_key: boolean;
  key_hint: string | null;
  gpu_id: string;
  count: number;
  cloud: "SECURE" | "COMMUNITY";
  kind: "gpu" | "cpu";
  cpu_id: string;
  vcpu: number;
  machine: RunpodMachine;
  budget: number;
  monthly_cap: number;
  month: string;
  month_spent: number;
}
/** The paid-run confirmation's numbers (one shape for RunPod and Modal): a quote plus the run's limits. */
export interface PaidEstimate extends Omit<MachineQuote, "gpus"> {
  provider: Provider;
  machine_source: "chosen" | "saved" | "defaults";
  /** the per-run limit buys less than the time limit: the run stops after this many minutes (Fable 2) */
  stops_after_minutes: number | null;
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
  /** minutes before the run starts: pod, packages and (RunPod) the volumes' upload and final-sync reserve */
  setup_minutes?: number;
  /** RunPod with volumes attached (M9c-1) */
  volumes?: import("./volumes").VolumePlan;
  /** a notebook session (M9b-2c): its limits, and the longest deadline the per-run limit allows */
  session?: SessionLimits & { max_deadline_minutes: number };
}
/** A paid notebook session's limits (docs/phases/M9b.md §9b.3): stop when idle, stop at the latest after. */
export interface SessionLimits {
  idle_minutes: number;
  deadline_minutes: number;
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
  /** "notebook": a notebook kernel session (M9b-2c), with `notebook` and `end_reason` */
  kind: "tests" | "train" | "command" | "notebook";
  status: string;
  notebook?: string;
  end_reason?: string | null;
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
  remote: { kind: string; host: string | null; pod_id: string | null; gpu: string | null; machine_name?: string | null; terminated: boolean } | null;
}

export const runners = {
  list: () => get<{ runners: Runner[]; runpod: RunpodSettings; modal: ModalSettings }>("/runners"),
  addSsh: (b: SshIn) => post<Runner>("/runners/ssh", b),
  update: (id: string, b: Partial<SshIn>) => patch<Runner>(`/runners/${enc(id)}`, b),
  remove: (id: string) => api<{ result: "deleted" | "archived" }>(`/runners/${enc(id)}`, { method: "DELETE" }),
  makeDefault: (id: string) => post<{ ok: boolean }>(`/runners/${enc(id)}/default`),
  test: (id: string) => post<TestOutcome>(`/runners/${enc(id)}/test`),
  saveRunpod: (b: Partial<Omit<RunpodSettings, "machine">> & { api_key?: string }) => put<RunpodSettings>("/runners/runpod", b),
  /** the picker's numbers; a partial machine fills in from Compute's defaults */
  quote: (provider: Provider, machine: Machine | null) => post<MachineQuote>(`/runners/${provider}/quote`, { machine }),
  gpus: () => get<{ gpus: Gpu[] }>("/runners/runpod/gpus"),
  saveModal: (b: { token_id?: string; token_secret?: string; gpu?: string; cpu?: number; memory_gib?: number; budget?: number; monthly_cap?: number }) =>
    put<ModalSettings>("/runners/modal", b),
  sweep: (provider: Provider = "runpod") => post<Sweep>(`/runners/${provider}/sweep`),
  choose: (levelId: string, runnerId: string | null) =>
    put<{ id: string; kind: RunnerKind; name: string; host: string | null }>(`/impl/levels/${enc(levelId)}/runner`, { runner_id: runnerId }),
  /** for a level or an experiment, on either paid provider */
  estimate: (owner: Owner, provider: Provider, b: Partial<PaidConfirm> & { continue_from?: { volume_id: string; version: number }; session?: SessionLimits } = {}) =>
    post<PaidEstimate>("/runs/estimate", { owner, provider, ...b }),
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

/** "T4 · 2 cores · 8 GiB" / "CPU pod · 4 vCPU" / "2 × RTX A4000 · community" — from the quote when there is one. */
export function machineSummary(provider: Provider, m: Machine, name?: string): string {
  if (provider === "runpod" && "kind" in m) {
    if (m.kind === "cpu") return name ?? `CPU pod · ${m.vcpu} vCPU`;
    return `${name ?? (m.count > 1 ? `${m.count} × ${m.gpu_id}` : m.gpu_id)} · ${m.cloud === "SECURE" ? "secure" : "community"}`;
  }
  return name ?? JSON.stringify(m);
}

/** Two machines are the same choice (key order and number formatting aside). */
export function sameMachine(a: Machine | null | undefined, b: Machine | null | undefined): boolean {
  if (!a || !b) return !a && !b;
  const ka = Object.keys(a).sort();
  const kb = Object.keys(b).sort();
  return ka.length === kb.length && ka.every((k, i) => k === kb[i] && String((a as never)[k]) === String((b as never)[k]));
}
