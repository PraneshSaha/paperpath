/** Notebooks in an experiment folder (docs/phases/M9b.md §9b.1): real .ipynb files, edited by cell
 * operations that the server merges into what's on disk. Outputs arrive already made safe (§9b.6). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { del, get, patch, post } from "./api";
import { useSSE } from "./sse";

export type CellType = "code" | "markdown" | "raw";
export type Output =
  | { k: "stream"; name: "stdout" | "stderr"; text: string; cut: boolean }
  | { k: "error"; ename: string; evalue: string; text: string; cut: boolean }
  | { k: "image"; mime: "image/png" | "image/jpeg" | "image/svg+xml"; b64: string }
  | { k: "html"; srcdoc: string }
  | { k: "markdown"; text: string; cut: boolean }
  | { k: "text"; text: string; cut: boolean }
  | { k: "note"; text: string }
  /** a live install (§9b.13): while it runs, what it installs; then one line per package */
  | { k: "pip"; running: true; reqs: string[] }
  | { k: "pip"; running: false; save: boolean; items: PipItem[] };
export type PipStatus = "installed" | "restart" | "stop_start" | "already" | "failed" | "refused";
export interface PipItem {
  req: string;
  name: string;
  status: PipStatus;
  version: string | null;
  /** the version already imported (a `restart`) */
  loaded: string | null;
  message: string;
}
/** how requirements.txt differs from what the live kernel has (§9b.13); installable: the additions that can go in live */
export interface ReqsDelta {
  add: string[];
  change: string[];
  remove: string[];
  installable: string[];
}
/** the notice's install into the running kernel */
export interface InstallView {
  state: "waiting" | "installing" | "done";
  /** uv's last line while it runs */
  line: string;
  result: { running: false; save: boolean; items: PipItem[] } | null;
  seq: number;
  pkgs: string[];
}
export interface Cell {
  id: string;
  type: CellType;
  source: string;
  execution_count?: number | null;
  outputs?: Output[];
  /** the kernel session that produced the outputs, and its generation (a Restart starts the next one) */
  session?: string | null;
  gen?: number | null;
}
/** unreachable: a host that hasn't answered for 20 s (the kernel may be fine); failed: it never started */
export type KernelStatus = "starting" | "idle" | "busy" | "lost" | "unreachable" | "failed";
export interface KernelView {
  id: string;
  status: KernelStatus;
  /** "This Mac", the SSH runner's name, or "RunPod" */
  runner: string;
  runner_id: string;
  kind: "local" | "ssh" | "runpod" | "modal";
  /** a paid machine (M9b-2c): billed while it's on; the page counts the cost so far from the rate */
  paid?: boolean;
  machine?: string | null;
  price_per_hr?: number;
  billing_since?: string;
  /** the pod's own end (the kernel's deadline_at is a little before it, to pull first) */
  pod_deadline?: string | null;
  /** a lost paid session: what it cost (billing stopped when the pod ended) */
  cost?: number | null;
  gen: number;
  idle_limit_s: number;
  /** seconds until the idle stop, while idle */
  idle_in_s?: number | null;
  /** a host's session ends here at the latest */
  deadline_at?: string | null;
  /** what a starting host session is doing */
  step?: string;
  /** why it's unreachable, or why it didn't start */
  error?: string;
  /** unreachable since */
  since?: string;
  started_at?: string;
  end_reason?: string;
  ended_at?: string;
  /** a live kernel: what requirements.txt has that it doesn't (or no longer has), and the notice's install (§9b.13) */
  reqs?: ReqsDelta | null;
  install?: InstallView | null;
}
export type CellMark = "queued" | "running" | "aborted" | "stale";
export interface NotebookView {
  path: string;
  rev: number;
  external: boolean;
  cells: Cell[];
  refused?: { index: number; reason: string }[];
  inserted?: string[];
  kernel: KernelView | null;
  marks: Record<string, CellMark>;
}
export type KernelOp = "interrupt" | "restart" | "keepalive" | "stop" | "restart_run_all";
export type CellOp =
  | { op: "set_source"; id: string; source: string }
  | { op: "insert"; after: string | null; type: "code" | "markdown"; id?: string; source?: string }
  | { op: "delete"; id: string }
  | { op: "move"; id: string; after: string | null }
  | { op: "set_type"; id: string; type: "code" | "markdown" };

const enc = encodeURIComponent;
const q = (path: string) => `?path=${enc(path)}`;

export const notebooks = {
  create: (eid: string, name?: string) => post<{ path: string }>(`/experiments/${enc(eid)}/notebooks`, name ? { name } : {}),
  get: (eid: string, path: string) => get<NotebookView>(`/experiments/${enc(eid)}/notebook${q(path)}`),
  apply: (eid: string, path: string, ops: CellOp[]) => patch<NotebookView>(`/experiments/${enc(eid)}/notebook${q(path)}`, { ops }),
  remove: (eid: string, path: string) => del(`/experiments/${enc(eid)}/notebook${q(path)}`),
  /** a kernel on this Mac, an SSH host or RunPod (`runnerId`; a pod needs the cost confirmation);
   * `runAll` runs every code cell once it's ready */
  start: (eid: string, path: string, runAll = false, runnerId = "local", confirm?: import("./impl").PaidConfirm) =>
    post<{ id: string }>(`/experiments/${enc(eid)}/notebook/kernel${q(path)}`, { run_all: runAll, runner_id: runnerId, confirm }),
  /** a host's kernel: send the files changed since they were sent (never deletes there) */
  push: (eid: string, path: string) => post<{ files: string[] }>(`/experiments/${enc(eid)}/notebook/kernel/push${q(path)}`, {}),
  /** a host's kernel: bring outputs/ back into sessions/<id>/outputs/ */
  pull: (eid: string, path: string) => post<{ files: string[] }>(`/experiments/${enc(eid)}/notebook/kernel/pull${q(path)}`, {}),
  /** these cells, in order (one batch when several), or every code cell when `cells` is omitted */
  run: (eid: string, path: string, cells?: string[]) => post<{ queued: number }>(`/experiments/${enc(eid)}/notebook/run${q(path)}`, cells ? { cells } : {}),
  kernel: (eid: string, path: string, op: KernelOp) => post<{ ok: boolean }>(`/experiments/${enc(eid)}/notebook/kernel/${op}${q(path)}`, {}),
  /** requirements.txt's new lines into the running kernel; pressed again while it's still queued, it's withdrawn */
  install: (eid: string, path: string) => post<{ queued?: string[]; withdrawn?: boolean }>(`/experiments/${enc(eid)}/notebook/kernel/install${q(path)}`, {}),
};

export const nbKey = (eid: string, path: string) => ["notebook", eid, path] as const;

/** A kernel in one of these states hasn't ended: its notebook can't be renamed or deleted. */
export const KERNEL_LIVE = new Set(["starting", "idle", "busy", "unreachable"]);

/** The notebook, refreshed when another tab (or, later, a kernel) changes it. */
export function useNotebook(eid: string, path: string) {
  const qc = useQueryClient();
  const query = useQuery({ queryKey: nbKey(eid, path), queryFn: () => notebooks.get(eid, path), staleTime: Infinity });
  useSSE(
    (ev) => {
      const e = ev as { experiment_id?: string; path?: string; rev?: number };
      const cur = qc.getQueryData<NotebookView>(nbKey(eid, path));
      if (e.experiment_id !== eid || e.path !== path) return;
      // a kernel event (status, a cell queued or done) always refreshes; an edit only when it's newer
      if ((ev as { type?: string }).type === "notebook.kernel" || !cur || (e.rev ?? 0) > cur.rev) void qc.invalidateQueries({ queryKey: nbKey(eid, path) });
    },
    ["notebook.changed", "notebook.kernel"],
  );
  return query;
}

/** A client-made cell id (nbformat 4.5 allows [A-Za-z0-9-_], 1–64): the new cell can be focused at once. */
export function newCellId(): string {
  return Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
}

/** Where a cell moves to: the id it goes after (null = first), or undefined when it can't move. */
export function moveTarget(ids: string[], id: string, dir: -1 | 1): string | null | undefined {
  const i = ids.indexOf(id);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= ids.length) return undefined;
  const rest = ids.filter((x) => x !== id);
  return j === 0 ? null : rest[j - 1];
}
