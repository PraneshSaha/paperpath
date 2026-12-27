/** The experiment workspace (docs/phases/M9a.md §9.11): every file full screen, with a pane listing the
 * experiment's folder and its attached volumes. API, types and the copy-path rules (tested). */
import { blob, get, post } from "./api";

const enc = encodeURIComponent;
const qs = (o: Record<string, string | number | undefined | null>) => {
  const p = Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "");
  return p.length ? `?${p.map(([k, v]) => `${k}=${enc(String(v))}`).join("&")}` : "";
};

export type EntryKind = "dir" | "notebook" | "text" | "image" | "other";
export interface TreeEntry {
  name: string;
  /** relative to the experiment folder, or to the volume's version */
  path: string;
  kind: EntryKind;
  size?: number;
  /** written here as you type (an experiment file PaperPath edits) */
  editable?: boolean;
  /** run-written (runs/, outputs/, sessions/) or a volume's saved version */
  read_only: boolean;
  renamable?: boolean;
  /** a notebook whose kernel hasn't ended */
  kernel_live?: boolean;
  /** in the copy runs and remote kernels get, so an experiment-relative path reaches it there */
  in_snapshot: boolean;
  /** a volume folder's file count */
  files?: number | null;
  /** copied from a parent experiment (M17) */
  source?: import("./journal").FileSource | null;
}
export interface Listing {
  dir: string;
  /** the folder on this Mac: the experiment folder, or the volume version's folder */
  root: string;
  entries: TreeEntry[];
  total: number;
  offset: number;
  more: number;
}
export interface VolListing extends Listing {
  volume_id: string;
  name: string;
  env_name: string;
  /** the version shown (the newest) */
  n: number;
}
export interface VolEntry {
  volume_id: string;
  name: string;
  env_name: string;
  n: number;
  root: string;
  entry: TreeEntry;
}

export const workspace = {
  tree: (eid: string, dir: string, offset = 0) => get<Listing>(`/experiments/${enc(eid)}/tree${qs({ dir, offset })}`),
  entry: (eid: string, path: string) => get<{ root: string; entry: TreeEntry }>(`/experiments/${enc(eid)}/entry${qs({ path })}`),
  image: (eid: string, path: string) => blob(`/experiments/${enc(eid)}/image${qs({ path })}`),
  reveal: (eid: string, path: string) => post<{ ok: boolean }>(`/experiments/${enc(eid)}/reveal`, { path }),
  volTree: (vid: string, dir: string, offset = 0) => get<VolListing>(`/volumes/${enc(vid)}/tree${qs({ dir, offset })}`),
  volEntry: (vid: string, path: string) => get<VolEntry>(`/volumes/${enc(vid)}/entry${qs({ path })}`),
  volFile: (vid: string, path: string, n: number) => get<{ path: string; n: number; text: string }>(`/volumes/${enc(vid)}/file${qs({ path, n })}`),
  volImage: (vid: string, path: string, n: number) => blob(`/volumes/${enc(vid)}/image${qs({ path, n })}`),
  volReveal: (vid: string, path: string, n?: number) => post<{ ok: boolean }>(`/volumes/${enc(vid)}/reveal`, { path, n: n ?? null }),
};

/** Where a pane row's paths point: the experiment folder, or a volume's version. */
export type Place = { kind: "exp"; root: string } | { kind: "vol"; root: string; env_name: string; name: string };

export interface PathCopy {
  /** what code uses */
  code: string;
  /** set when `code` works on this Mac only (not in a run's copy or a remote kernel) */
  macOnly: boolean;
  /** a note for the menu, e.g. that Modal notebooks get no volumes */
  note?: string;
  /** the full path on this Mac */
  mac: string;
}

const join = (root: string, rel: string) => (rel ? `${root.replace(/\/$/, "")}/${rel}` : root);

/** The two paths a row's menu copies (docs/phases/M9a.md §9.11, Fable 1–2): an experiment-relative path when
 * runs and remote kernels have the file too (their working folder is a copy of the experiment's), else the
 * full path, marked this-Mac-only; for a volume, `os.environ["PP_VOL_…"]` plus the path inside it. */
export function pathsFor(place: Place, e: Pick<TreeEntry, "path" | "in_snapshot">): PathCopy {
  const mac = join(place.root, e.path);
  if (place.kind === "vol") {
    const env = `os.environ["${place.env_name}"]`;
    return { code: e.path ? `${env} + "/${e.path}"` : env, macOnly: false, note: "Modal notebooks don't get volumes", mac };
  }
  if (!e.path) return { code: ".", macOnly: false, mac };
  return e.in_snapshot ? { code: e.path, macOnly: false, mac } : { code: mac, macOnly: true, mac };
}

/** The folders that hold `path` (to open in the pane): "a/b/c.py" → ["a", "a/b"]. */
export function ancestors(path: string): string[] {
  const parts = path.split("/").filter(Boolean);
  return parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join("/"));
}

/** The pane row id of a file: an experiment path, or "vol:<id>/<path>" for a volume's. */
export const rowId = (vol: string | undefined, path: string) => (vol ? `vol:${vol}/${path}` : path);

/** Copy text; false when the browser refuses (the caller says so). */
export async function copyText(text: string): Promise<boolean> {
  try {
    // a browser can leave writeText pending (unfocused tab, a permission it never asks): fall back after 1.5 s
    await Promise.race([navigator.clipboard.writeText(text), new Promise((_, no) => setTimeout(() => no(new Error("timeout")), 1500))]);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    ta.remove();
    return ok;
  }
}
