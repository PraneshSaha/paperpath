/** Experiments and the research journal (docs/phases/M9a.md §9.2): API and types. */
import { api, del, download, get, patch, post, put } from "./api";
import type { EnvState, PaidConfirm } from "./impl";

const enc = encodeURIComponent;

export type ExperimentStatus = "planned" | "running" | "done" | "dropped";
export const EXPERIMENT_STATUSES: ExperimentStatus[] = ["planned", "running", "done", "dropped"];
export const TIME_LIMITS = [600, 1800, 3600, 7200, 21600] as const;

export interface PaperBrief {
  id: number;
  title: string;
  year: number | null;
  /** on an experiment's page (M16): why it's linked */
  purpose?: Purpose | null;
}
export interface ExperimentBrief {
  id: string;
  title: string;
  status: ExperimentStatus;
  updated_at: string;
  last_entry_at: string | null;
  papers: string[];
  /** M17: the experiments it was forked from, in order */
  parents: string[];
}
/** M17: the fork graph, once for every view (removed experiments only while a live descendant keeps them). */
export interface LineageNode {
  id: string;
  title: string;
  status: ExperimentStatus;
  deleted: boolean;
  created_at: string;
}
export interface Lineage {
  nodes: LineageNode[];
  /** [parent, child] */
  edges: [string, string][];
}
/** A copied file's provenance (M17 §17.1.7). */
export interface FileSource {
  experiment_id: string;
  title: string;
  /** in the parent's folder when it was forked */
  path: string;
  deleted: boolean;
  /** the child's bytes differ from what it got */
  changed: boolean;
  /** the parent's file is still there to open */
  available: boolean;
}
export interface ExpFile {
  path: string;
  size: number;
  editable: boolean;
  /** an .ipynb: opens in the notebook editor (docs/phases/M9b.md, the workspace M9a §9.11) */
  notebook: boolean;
  /** can be renamed here (not requirements.txt or main.py, not too deep or oddly named) — §9b.11 */
  renamable: boolean;
  /** a notebook whose kernel hasn't ended: stop it before renaming */
  kernel_live: boolean;
  /** copied from a parent (M17) */
  source?: FileSource | null;
}
export interface ExpRun {
  id: string;
  status: string;
  created_at: string;
  ended_at: string | null;
  cost: number | null;
  runner: string | null;
  runner_kind: string | null;
  seconds: number | null;
  /** M11-3: what the run's outputs/metrics.json reported, or why it couldn't be read */
  metrics: Record<string, number> | null;
  metrics_error: string | null;
  /** the volumes it attached and how their sync went (M9c-1) */
  volumes: import("./volumes").Attachment[];
}
/** "Continue from" a volume's version: the next run attaches it read-write and gets PP_RESUME_FROM. */
export interface ContinueFrom {
  volume_id: string;
  version: number;
  name: string;
}
export interface Experiment {
  id: string;
  title: string;
  hypothesis: string | null;
  status: ExperimentStatus;
  command: string;
  timeout_s: number;
  runner_id: string | null;
  papers: PaperBrief[];
  /** the questions under test, in the order added (M11) */
  items: import("./passes").ResearchItem[];
  live_run: string | null;
  /** this experiment's machine per paid provider; a missing one means Compute's defaults (M9a-4) */
  machines: Partial<Record<import("./runners").Provider, import("./runners").Machine>>;
  folder: string;
  files: ExpFile[];
  runs: ExpRun[];
  /** the volumes its runs attach by default (M9c-1) */
  volumes: import("./volumes").ExpVolume[];
  env: { hash: string; packages: string[]; dropped: string[]; state: EnvState | null };
  /** the notebook kernel's own environment (requirements + ipykernel), M9b */
  nb_env: { hash: string; state: EnvState | null };
  /** started coding → first run → done (M15) */
  milestones: import("./speed").Milestones;
  /** M17: what it was forked from (with files copied), its live forks, and whether it's in the graph */
  parents: { id: string; title: string; deleted: boolean; files: number }[];
  children: { id: string; title: string }[];
  in_graph: boolean;
}
export interface EntryRun {
  id: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  cost: number | null;
  seconds: number | null;
  error: string | null;
  runner: string | null;
  runner_kind: string | null;
  log_tail: string[];
  metrics: Record<string, number> | null;
  metrics_error: string | null;
}
export interface EntrySession {
  id: string;
  notebook: string;
  started_at: string;
  ended_at: string | null;
  end_reason: string | null;
  runner_kind: string | null;
  /** the runner's name (an SSH host's) */
  runner: string | null;
  cost: number | null;
  cells: number;
  errors: number;
  /** a host's session: what outputs/ held when it came back at the end (null: it couldn't) */
  pulled?: string[] | null;
  /** a pod's machine ("RTX A4000", M9b-2c) */
  machine?: string | null;
}
export interface Entry {
  id: string;
  kind: "note" | "run" | "session" | "finding";
  body: string;
  created_at: string;
  updated_at: string;
  experiment: { id: string; title: string } | null;
  paper: { id: number; title: string } | null;
  run: EntryRun | null;
  /** a notebook kernel session (M9b) */
  session?: EntrySession | null;
  /** a finding, merged into the timeline (M11) */
  finding: import("./passes").Finding | null;
}
/** What "Test in an experiment" fills in from the chosen questions (M11). */
export interface Prefill {
  items: import("./passes").ResearchItem[];
  title: string;
  papers: PaperBrief[];
  /** experiments already testing any of them: shown, never blocking */
  existing: { id: string; title: string; status: ExperimentStatus }[];
}
export interface NewExperiment {
  title: string;
  hypothesis: string;
  paper_ids: number[];
  item_ids?: string[];
  /** M16: link this paper as the experiment's pass 4 paper, or toward its Reproduce goal (one of them) */
  pass4_paper_id?: number | null;
  reproduce_paper_id?: number | null;
  /** pass 4's "Done when", written into main.py's docstring */
  done_when?: string;
  /** M17: copy picked files from up to four parents */
  fork?: ForkRequest;
}
/** One parent of a fork: a ticked folder is one include, an unticked file under it one exclude. */
export interface ForkParentPick {
  experiment_id: string;
  include: string[];
  exclude: string[];
}
export type ClashChoice =
  | { path: string; take: string }
  | { path: string; rename: { experiment_id: string; to: string } }
  | { path: string; leave_out: string };
export interface ForkRequest {
  parents: ForkParentPick[];
  clear_outputs: boolean;
  digest: string;
  clashes: ClashChoice[];
  requirements: Record<string, string>;
  volumes: { volume_id: string; mode: "ro" | "rw" }[];
}
export interface ClashOption {
  experiment_id: string;
  path: string;
  size: number;
  sha256: string | null;
  renamable: boolean;
  /** the "keep both" prefill, or null when it fails the rename rules */
  suggest: string | null;
}
export interface Clash {
  path: string;
  key: string;
  main: boolean;
  /** parents holding a folder where this is a file */
  folder_from: string[];
  options: ClashOption[];
  identical: boolean;
  renamable: boolean;
}
export interface ReqLine {
  line: string;
  from: string[];
}
/** What a fork would copy (the server's plan): counts per parent, clashes and conflicts to resolve. */
export interface ForkPlan {
  digest: string;
  parents: { id: string; title: string; status: ExperimentStatus; short: string; files: number; total: number; bytes: number; requirements: boolean }[];
  clashes: Clash[];
  requirements: {
    lines: { name: string; line: string | null; from: string[] }[];
    conflicts: { name: string; options: ReqLine[] }[];
    installed: ReqLine[];
    never_installed: ReqLine[];
    verbatim: string | null;
  };
  volumes: { items: { volume_id: string; name: string; modes: Record<string, "ro" | "rw">; conflict: boolean }[]; conflicts: string[] };
  notebooks: { count: number; bytes: number; byte_cloned: { experiment_id: string; path: string; why: string }[] };
  totals: { files: number; bytes: number; over_snapshot: boolean };
  prefill: { title: string; hypothesis: string; papers: PaperBrief[]; command: string; timeout_s: number };
  warnings: string[];
}
/** Why an experiment is linked to a paper (M16): its pass 4 code, toward Reproduce, or nothing. */
export type Purpose = "pass4" | "reproduce";
export type ExperimentPatch = Partial<Pick<Experiment, "title" | "hypothesis" | "status" | "command" | "timeout_s" | "runner_id">>;

function qs(p: Record<string, string | number | null | undefined>): string {
  const s = Object.entries(p)
    .filter(([, v]) => v != null && v !== "")
    .map(([k, v]) => `${k}=${enc(String(v))}`)
    .join("&");
  return s ? `?${s}` : "";
}

/** a file name from a title */
export function slug(s: string): string {
  return (
    s
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 60) || "experiment"
  );
}

export const journal = {
  experiments: () => get<{ experiments: ExperimentBrief[]; lineage: Lineage }>("/experiments"),
  /** M17: what a fork would copy (read only) */
  forkPlan: (b: { parents: ForkParentPick[]; clear_outputs: boolean }) => post<ForkPlan>("/experiments/fork-plan", b),
  prefill: (itemIds: string[]) => get<Prefill>(`/experiments/prefill?${itemIds.map((i) => `item_ids=${enc(i)}`).join("&")}`),
  linkItems: (id: string, itemIds: string[]) => put<{ ok: boolean }>(`/experiments/${enc(id)}/items`, { item_ids: itemIds }),
  unlinkItem: (id: string, itemId: string) => del(`/experiments/${enc(id)}/items/${enc(itemId)}`),
  create: (b: NewExperiment) => post<{ id: string }>("/experiments", b),
  get: (id: string) => get<Experiment>(`/experiments/${enc(id)}`),
  update: (id: string, b: ExperimentPatch) => patch<{ ok: boolean }>(`/experiments/${enc(id)}`, b),
  remove: (id: string) => api<{ moved_to: string | null }>(`/experiments/${enc(id)}`, { method: "DELETE" }),
  link: (id: string, paperId: number, on: boolean) => post<{ ok: boolean }>(`/experiments/${enc(id)}/papers`, { paper_id: paperId, on }),
  /** M16: Use for pass 4 / Count toward Reproduce, and undo (null) */
  setPurpose: (id: string, paperId: number, purpose: Purpose | null) => put<{ ok: boolean }>(`/experiments/${enc(id)}/papers/${paperId}/purpose`, { purpose }),
  open: (id: string) => post<{ ok: boolean }>(`/experiments/${enc(id)}/open`),
  exportMd: (id: string, title: string) => download(`/experiments/${enc(id)}/export`, `${slug(title)}.md`),
  readFile: (id: string, path: string) => get<{ path: string; text: string }>(`/experiments/${enc(id)}/file${qs({ path })}`),
  writeFile: (id: string, path: string, text: string) => put<{ ok: boolean }>(`/experiments/${enc(id)}/file`, { path, text }),
  deleteFile: (id: string, path: string) => del(`/experiments/${enc(id)}/file${qs({ path })}`),
  /** a new name in the same folder (a notebook keeps .ipynb); the new path back */
  renameFile: (id: string, path: string, name: string) => post<{ path: string }>(`/experiments/${enc(id)}/file/rename`, { path, name }),
  /** the Run card's Change: this provider's machine for the next runs (null: Compute's defaults again) */
  setMachine: (id: string, provider: import("./runners").Provider, machine: import("./runners").Machine | null) =>
    put<{ machines: Experiment["machines"] }>(`/experiments/${enc(id)}/machine`, { provider, machine }),
  /** `confirm`: what the paid-run drawer showed (Modal or RunPod); nothing for this Mac or SSH */
  run: (id: string, confirm?: PaidConfirm, cont?: ContinueFrom | null) =>
    post<{ run_id: string }>(`/experiments/${enc(id)}/run`, {
      ...(confirm ? { confirm } : {}),
      ...(cont ? { continue_from: { volume_id: cont.volume_id, version: cont.version } } : {}),
    }),
  entries: (f: { experiment_id?: string; kind?: string; paper_id?: number; item_id?: string } = {}) => get<{ entries: Entry[] }>(`/journal${qs(f)}`),
  addNote: (b: { body: string; experiment_id?: string; paper_id?: number }) => post<{ id: string }>("/journal", b),
  editEntry: (id: string, body: string) => patch<{ ok: boolean }>(`/journal/${enc(id)}`, { body }),
  deleteEntry: (id: string) => del(`/journal/${enc(id)}`),
};

// ---- pure helpers (tested) ---------------------------------------------------------------------------
/** "Today", "Yesterday", or "12 Dec" (with the year when it isn't this year). */
export function dayLabel(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((start(now) - start(d)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return d.toLocaleDateString([], { day: "numeric", month: "short", ...(d.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}) });
}

/** Entries grouped by day, newest day first, keeping their order. */
export function byDay<T extends { created_at: string }>(xs: T[], now: Date = new Date()): { day: string; items: T[] }[] {
  const out: { day: string; items: T[] }[] = [];
  for (const x of xs) {
    const day = dayLabel(x.created_at, now);
    const last = out[out.length - 1];
    if (last && last.day === day) last.items.push(x);
    else out.push({ day, items: [x] });
  }
  return out;
}

export function limitLabel(s: number): string {
  return s < 3600 ? `${s / 60} min` : `${s / 3600} h`;
}

export function duration(s: number | null | undefined): string {
  if (s == null) return "";
  if (s < 90) return `${s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} min ${Math.round(s % 60)} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
