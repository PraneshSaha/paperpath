/** Volumes (docs/phases/M9c.md, M9c-1): named folders on this Mac that runs attach read-only or read-write,
 * with versions; API and types. */
import { del, get, patch, post, put } from "./api";

const enc = encodeURIComponent;

export type VolumeMode = "ro" | "rw";

export interface VolumeVersion {
  n: number;
  files: number;
  bytes: number;
  state: string;
  run_id: string | null;
  session_id: string | null;
  note: string | null;
  pinned: boolean;
  /** kept because a run or notebook reads it, or it's being written from */
  held: boolean;
  created_at: string;
}
export interface Volume {
  id: string;
  name: string;
  env_name: string;
  keep_versions: number;
  checkpoint_glob: string | null;
  created_at: string;
  latest: number | null;
  files: number;
  bytes: number;
  versions: VolumeVersion[];
  /** top-level files and folders of the latest version, largest first */
  top: { name: string; files: number; bytes: number }[];
  last_used: { run_id: string | null; session_id: string | null; mode: VolumeMode; state: string; at: string } | null;
  /** the run or notebook writing it now */
  writer: string | null;
  /** the newest complete checkpoint in the latest version (what Continue from resumes) */
  checkpoint: string | null;
}
export interface VolumeList {
  volumes: Volume[];
  bytes: number;
  quota: number;
  clones: boolean;
}
/** A volume an experiment's runs attach by default. */
export interface ExpVolume {
  volume_id: string;
  mode: VolumeMode;
  name: string;
  env_name: string;
  bytes: number;
}
/** A run's (or notebook's) attachment and its sync state. */
export interface Attachment {
  id: string;
  volume_id: string;
  name: string;
  env_name: string;
  mode: VolumeMode;
  version_in: number;
  version_out: number | null;
  resume_from: string | null;
  state: string;
  sync_state: "synced" | "partial" | "failed" | null;
  last_sync_at: string | null;
  message: string | null;
}
/** What the RunPod confirmation adds for attached volumes (runpod.plan_volumes). */
export interface VolumePlan {
  bytes: number;
  back_bytes: number;
  upload_s: number;
  upload_minutes: [number, number];
  reserve_s: number;
  keep_s: number;
  disk_gb: number;
  reason: string | null;
  attached: { name: string; mode: VolumeMode; bytes: number }[];
}

export const KEEP_UP_MINUTES = [0, 15, 30, 60] as const;
export const KEEP_VERSIONS = [1, 2, 3, 5, 10, 20] as const;
export const MODE_LABEL: Record<VolumeMode, string> = { ro: "Read-only", rw: "Read-write" };

export const volumes = {
  list: () => get<VolumeList>("/volumes"),
  get: (id: string) => get<Volume>(`/volumes/${enc(id)}`),
  create: (name: string, fromRun?: string) => post<Volume>("/volumes", { name, from_run: fromRun ?? null }),
  update: (id: string, b: { keep_versions?: number; checkpoint_glob?: string | null; pin?: { n: number; on: boolean } }) => patch<Volume>(`/volumes/${enc(id)}`, b),
  remove: (id: string) => del(`/volumes/${enc(id)}`),
  setExperiment: (eid: string, vols: { volume_id: string; mode: VolumeMode }[]) =>
    put<{ volumes: ExpVolume[]; warning: string | null }>(`/experiments/${enc(eid)}/volumes`, { volumes: vols }),
};

/** "synced at the end · new version v4" / "syncing" / "partial: …" — one line per attachment. */
export function syncText(a: Attachment, live: boolean): string {
  if (a.mode === "ro") return `v${a.version_in} read-only`;
  if (a.sync_state === "failed") return a.message ?? "Its changes didn't come back.";
  if (a.sync_state === "partial") return `${a.message ?? "partly synced"}${a.version_out ? ` · version v${a.version_out}` : ""}`;
  if (a.version_out) return `synced at the end · new version v${a.version_out} (v${a.version_in} kept as it was)`;
  if (live) return a.last_sync_at ? `synced ${ago(a.last_sync_at)}` : a.state === "syncing" ? "syncing…" : `from v${a.version_in}, not synced yet`;
  return a.state === "released" ? `no changes · still v${a.version_in}` : `from v${a.version_in}`;
}

export function ago(iso: string, now = Date.now()): string {
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
}

/** A version's origin in words. */
export function versionWhat(v: VolumeVersion): string {
  if (v.run_id) return v.note ? `${v.note} · run ${v.run_id}` : `Run end · run ${v.run_id}`;
  if (v.session_id) return `Notebook end · ${v.session_id}`;
  return v.note ?? (v.n === 1 ? "Created" : "Version");
}
