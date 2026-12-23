/** Library + reader API types and calls (mirrors backend/paperpath/api/library.py and reader.py). */
import { ApiError, del, get, patch, post, put, token } from "./api";
import type { NextStep } from "./steps";

export type PaperStatus = "unread" | "reading" | "finished" | "attention" | "metadata";
export type ParseStatus = "queued" | "parsing" | "parsed" | "no_text" | "failed" | "missing";
export type IdentifyStatus = "confirmed" | "needs_confirm" | "unidentified" | null;

export interface JobBrief {
  id: string;
  kind: string;
  status: string;
  progress: number | null;
  stage: string | null;
}

export interface PaperItem {
  id: number;
  title: string;
  year: number | null;
  venue: string | null;
  authors: string[];
  arxiv_id: string | null;
  doi: string | null;
  citation_count: number | null;
  added_at: string;
  status: PaperStatus;
  file: {
    id: number;
    parse_status: ParseStatus;
    parse_error: string | null;
    identify_status: IdentifyStatus;
    page_count: number | null;
    source: string;
    name?: string | null;
    in_place?: boolean;
  } | null;
  progress: { last_page: number; max_page: number; active_seconds: number; finished: boolean } | null;
  job?: JobBrief | null;
}

export interface Candidate {
  title: string;
  year: number | null;
  authors: string[];
  ids: Record<string, string>;
  score: number;
  via: string;
}

export interface PaperDetail extends PaperItem {
  abstract: string | null;
  tldr: string | null;
  s2_id: string | null;
  openalex_id: string | null;
  oa_pdf_url: string | null;
  in_library: boolean;
  candidates: Candidate[];
  files: { id: number; source: string; parse_status: ParseStatus; arxiv_version: number | null; created_at: string }[];
}

export interface LibraryPage {
  items: PaperItem[];
  total: number;
  counts: Record<"all" | "unread" | "reading" | "finished" | "attention" | "metadata", number>;
  next: number | null;
}

export interface ImportOut {
  imported: { file_id: number; paper_id: number; duplicate: boolean; title: string }[];
  errors: { name: string; error: string }[];
  jobs: string[];
}

export interface ArxivHit {
  arxiv_id: string;
  title: string;
  authors: string[];
  year: number | null;
  abstract: string;
  in_library: number | null;
}

export interface Watched {
  id: string;
  path: string;
  recursive: boolean;
  enabled: boolean;
  last_scan_at: string | null;
  files: number;
  exists: boolean;
}

export interface HighlightTag {
  id: string;
  name: string;
  color: string;
}
export type ReaderTheme = "light" | "sepia" | "dark";
export interface ReaderSettings {
  theme: ReaderTheme;
  tags: HighlightTag[];
  embedding_backend: "fastembed" | "ollama" | "off";
  /** M13: paint question marks on the page (written only through setQuestionMarks) */
  question_marks?: boolean;
}

export interface ReaderBoot {
  paper: { id: number; title: string; year: number | null; authors: string[]; arxiv_id: string | null; doi: string | null; venue: string | null };
  file: { id: number; page_count: number | null; parse_status: ParseStatus; parse_error: string | null; sha256: string; exists: boolean } | null;
  progress: { last_page: number; max_page: number; active_seconds: number; finished: boolean } | null;
  tags: HighlightTag[];
  theme: ReaderTheme;
  annotation_count: number;
  /** Nodes of this paper on active paths (M4: stepper and quiz). */
  nodes: { id: string; path_id: string; path_title: string; status: string }[];
}

export type Rect = [number, number, number, number];
export type AnnotationKind = "highlight" | "note" | "area" | "thread";
export interface Annotation {
  id: string;
  paper_id: number;
  kind: AnnotationKind;
  tag: string | null;
  color: string | null;
  page: number;
  rects: Rect[];
  quote: string | null;
  note_md: string | null;
  has_image: boolean;
  is_orphaned: boolean;
  anchor_sha: string | null;
  created_at: string;
  updated_at: string;
}

export interface Section {
  id: string;
  idx: number;
  title: string;
  level: number;
  page: number;
  page_end: number;
}

export interface PaperCard {
  id: number;
  title: string;
  year: number | null;
  citation_count: number | null;
  tldr: string | null;
  abstract: string | null;
  in_library: boolean;
  has_file: boolean;
  open_access: boolean;
  authors: string[];
  venue: string | null;
}
export interface BibEntry {
  id: string;
  idx: number;
  marker: string | null;
  raw: string;
  title_guess: string;
  page: number;
  rects: Rect[];
  confidence: number | null;
  paper: PaperCard | null;
}
export interface CitationHit {
  rect: Rect;
  entries: string[];
  source: "link" | "numeric" | "authoryear";
}
export interface Citations {
  entries: BibEntry[];
  hits: Record<string, CitationHit[]>;
}

// ---- calls ----------------------------------------------------------------------------------------
export const lib = {
  list: (q: { q?: string; status?: string; sort?: string; offset?: number }) => {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== "") p.set(k, String(v));
    return get<LibraryPage>(`/library/papers?${p}`);
  },
  paper: (id: number) => get<PaperDetail>(`/library/papers/${id}`),
  upload: async (files: File[]): Promise<ImportOut> => {
    const fd = new FormData();
    for (const f of files) fd.append("files", f, f.name);
    return uploadForm<ImportOut>("/library/import", fd);
  },
  importPaths: (body: { paths?: string[]; folder?: string; recursive?: boolean }) => post<ImportOut>("/library/import/paths", body),
  watched: () => get<Watched[]>("/library/watched"),
  watch: (path: string, recursive = true) => post<{ id: string; path: string }>("/library/watched", { path, recursive }),
  unwatch: (id: string) => del(`/library/watched/${id}`),
  scan: (id: string) => post<{ added: number }>(`/library/watched/${id}/scan`),
  arxivSearch: (q: string, start = 0) => post<{ items: ArxivHit[]; next: number | null }>("/library/arxiv/search", { q, start }),
  fetch: (body: { arxiv_id?: string; paper_id?: number }) => post<{ paper_id: number; job_id: string | null; already: boolean }>("/library/fetch", body),
  identify: (id: number, body: { choice?: number; arxiv_id?: string; doi?: string; keep_unidentified?: boolean; again?: boolean }) =>
    post<{ paper_id: number; job_id?: string }>(`/library/papers/${id}/identify`, body),
  retry: (id: number) => post<{ job_id: string }>(`/library/papers/${id}/retry`),
  remove: (id: number) => api_delete<{ removed: number; deleted_files: number }>(`/library/papers/${id}`),
  uploadFor: (id: number, file: File) => {
    const fd = new FormData();
    fd.append("files", file, file.name);
    return uploadForm<{ file_id: number; jobs: string[] }>(`/library/papers/${id}/upload`, fd);
  },
};

export const reader = {
  boot: (paperId: number) => get<ReaderBoot>(`/papers/${paperId}/reader`),
  sections: (paperId: number) => get<Section[]>(`/papers/${paperId}/sections`),
  annotations: (paperId: number) => get<Annotation[]>(`/papers/${paperId}/annotations`),
  citations: (fileId: number) => get<Citations>(`/files/${fileId}/citations`),
  resolve: (fileId: number, entryId: string) => post<{ paper: PaperCard | null; searched?: string }>(`/files/${fileId}/bib/${encodeURIComponent(entryId)}/resolve`),
  create: (fileId: number, body: { kind: AnnotationKind; page: number; rects: Rect[]; tag?: string | null; color?: string | null; note_md?: string | null }) =>
    post<Annotation>(`/files/${fileId}/annotations`, body),
  update: (fileId: number, id: string, body: { tag?: string | null; color?: string | null; note_md?: string | null }) =>
    patch<Annotation>(`/files/${fileId}/annotations/${id}`, body),
  remove: (fileId: number, id: string) => del(`/files/${fileId}/annotations/${id}`),
  putImage: async (fileId: number, id: string, png: Blob) => {
    const res = await fetch(`/api/files/${fileId}/annotations/${id}/image`, {
      method: "POST",
      headers: { "x-paperpath-token": token(), "content-type": "image/png" },
      body: png,
    });
    if (!res.ok) throw new ApiError(res.status, "couldn't save the crop");
  },
  imageUrl: (fileId: number, id: string, v = "") => `/api/files/${fileId}/annotations/${id}/image?t=${encodeURIComponent(token())}${v && `&v=${v}`}`,
  pdfUrl: (fileId: number) => `/api/files/${fileId}/pdf?t=${encodeURIComponent(token())}`,
  exportPdf: (fileId: number) => post<{ count: number; name: string; url: string; path: string }>(`/files/${fileId}/export`),
  exportedUrl: (fileId: number) => `/api/files/${fileId}/annotated.pdf?t=${encodeURIComponent(token())}`,
  progress: (paperId: number, body: { page: number; active_s?: number; finished?: boolean }) =>
    put<{ last_page: number; pages_seen: number; active_seconds: number; finished: boolean; next_step?: NextStep | null }>(`/papers/${paperId}/progress`, body),
  settings: () => get<ReaderSettings>("/settings/reader"),
  saveSettings: (s: ReaderSettings) => put<ReaderSettings>("/settings/reader", s),
  /** M13: this one setting, never the whole object (that PUT rewrites tags and can queue a re-embed) */
  setQuestionMarks: (on: boolean) => put<{ on: boolean }>("/settings/reader/question-marks", { on }),
};

async function uploadForm<T>(path: string, fd: FormData): Promise<T> {
  const res = await fetch(`/api${path}`, { method: "POST", headers: { "x-paperpath-token": token() }, body: fd });
  const text = await res.text();
  const body = text ? (JSON.parse(text) as unknown) : undefined;
  if (!res.ok) {
    const d = body && typeof body === "object" && "detail" in body ? String((body as { detail: unknown }).detail) : `HTTP ${res.status}`;
    throw new ApiError(res.status, d, body);
  }
  return body as T;
}

async function api_delete<T>(path: string): Promise<T> {
  const res = await fetch(`/api${path}`, { method: "DELETE", headers: { "x-paperpath-token": token() } });
  const body = (await res.json().catch(() => undefined)) as unknown;
  if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`, body);
  return body as T;
}

// ---- small shared helpers ----------------------------------------------------------------------------
export function authorsLine(a: string[], max = 3): string {
  if (!a.length) return "";
  return a.length > max ? `${a.slice(0, max).join(", ")} et al.` : a.join(", ");
}

export const STATUS_LABEL: Record<PaperStatus, string> = {
  unread: "Unread",
  reading: "Reading",
  finished: "Finished",
  attention: "Needs attention",
  metadata: "No PDF yet",
};
