/** Typed fetch wrapper. Every /api call carries the per-launch token the backend injects into index.html. */
import { noteServedPage } from "./appUpdate";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly body?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function readToken(doc: Document = document): string {
  return doc.querySelector<HTMLMetaElement>('meta[name="paperpath-token"]')?.content ?? "";
}

let tokenCache: string | null = null;
export function token(): string {
  tokenCache ??= readToken();
  return tokenCache;
}
/** Tests only. */
export function _setToken(t: string | null): void {
  tokenCache = t;
}

/**
 * The token is per server launch. After a restart, an open tab still holds the old one, so re-read it
 * from the page the server now serves (same origin; `/` needs no token) and keep the tab working.
 * Concurrent callers share one in-flight refresh.
 */
let refreshing: Promise<boolean> | null = null;
export function refreshToken(fetcher: typeof fetch = fetch): Promise<boolean> {
  refreshing ??= (async () => {
    try {
      const html = await (await fetcher("/", { cache: "no-store" })).text();
      const served = new DOMParser().parseFromString(html, "text/html");
      noteServedPage(served); // a restart may also bring new page code: offer a reload
      const fresh = readToken(served);
      const changed = Boolean(fresh) && fresh !== tokenCache;
      if (fresh) tokenCache = fresh;
      return changed;
    } catch {
      return false;
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
}

function messageFrom(status: number, body: unknown): string {
  if (body && typeof body === "object") {
    const b = body as Record<string, unknown>;
    if (typeof b.detail === "string") return b.detail;
    // a structured detail (M16): {message, missing?, current?}
    if (b.detail && typeof b.detail === "object" && typeof (b.detail as { message?: unknown }).message === "string") return (b.detail as { message: string }).message;
    if (Array.isArray(b.detail)) {
      return b.detail
        .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : String(d)))
        .join("; ");
    }
    if (b.error === "bad_token") return "This tab's session token is stale. Reload the page.";
    if (typeof b.error === "string") return b.error;
  }
  return `HTTP ${status}`;
}

/** One request with the app's token (header only: query tokens are refused outside events and files). */
async function request(path: string, init: RequestInit & { json?: unknown } = {}): Promise<Response> {
  const { json, headers, ...rest } = init;
  const send = () => {
    const h = new Headers(headers);
    h.set("x-paperpath-token", token());
    if (json !== undefined) h.set("content-type", "application/json");
    return fetch(`/api${path}`, { ...rest, headers: h, body: json !== undefined ? JSON.stringify(json) : rest.body });
  };
  const res = await send();
  // a 403 right after a server restart = stale token: refresh once, retry once
  if (res.status === 403 && (await refreshToken())) return send();
  return res;
}

export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const res = await request(path, init);
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let body: unknown = undefined;
  try {
    body = text ? JSON.parse(text) : undefined;
  } catch {
    body = text;
  }
  if (!res.ok) throw new ApiError(res.status, messageFrom(res.status, body), body);
  return body as T;
}

/** The error a non-JSON-expecting request failed with (the server's message when it sent one). */
async function failure(res: Response): Promise<ApiError> {
  const text = await res.text();
  let body: unknown = text;
  try {
    body = JSON.parse(text);
  } catch {
    /* plain text */
  }
  return new ApiError(res.status, messageFrom(res.status, body), body);
}

/** Save a file the server sends (a plain <a href download> can't carry the token, so it would get a 403).
 * The name comes from the server's Content-Disposition, else `fallback`. */
export async function download(path: string, fallback: string): Promise<string> {
  const res = await request(path);
  if (!res.ok) throw await failure(res);
  const name = fileName(res.headers.get("content-disposition")) ?? fallback;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  return name;
}

/** Bytes the server sends, as a Blob (an <img src> can't carry the token header: show it from a blob URL). */
export async function blob(path: string): Promise<Blob> {
  const res = await request(path);
  if (!res.ok) throw await failure(res);
  return res.blob();
}

export function fileName(disposition: string | null): string | null {
  const m = disposition?.match(/filename="([^"]+)"/);
  return m ? m[1] : null;
}

export const get = <T>(p: string) => api<T>(p);
export const post = <T>(p: string, json?: unknown) => api<T>(p, { method: "POST", json: json ?? {} });
export const put = <T>(p: string, json: unknown) => api<T>(p, { method: "PUT", json });
export const patch = <T>(p: string, json: unknown) => api<T>(p, { method: "PATCH", json });
export const del = (p: string) => api<void>(p, { method: "DELETE" });

// ---- response types (mirrors backend/paperpath/api/*.py) -----------------------------------------
export type ProviderKind = "claude_code" | "codex" | "api" | "ollama";
export interface Provider {
  id: string;
  kind: ProviderKind;
  provider: string | null;
  name: string;
  model: string | null;
  base_url: string | null;
  is_default: boolean;
  has_key: boolean;
  capabilities?: { last_test?: TestResult & { at: string } };
}
export interface Catalogue {
  api: { id: string; installed: boolean; install_hint: string | null }[];
  codex: { logged_in: boolean; mode: string | null; usable: boolean; hint: string | null; default_model: string | null; cli: boolean };
  claude_code: { cli: boolean };
  terms?: { warning: Partial<Record<ProviderKind, string>>; url: string; subscription_kinds: ProviderKind[] };
  ollama: { reachable: boolean; error?: string; models: { name: string; size_gb: number; family: string | null }[] };
  roles: string[];
}
export interface TestCheck {
  name: string;
  ok: boolean;
  ms?: number;
  error?: string;
}
export interface TestResult {
  ok: boolean;
  full_capability?: boolean;
  stage?: string;
  error?: string;
  checks?: TestCheck[];
}
export interface Routing {
  roles: string[];
  routing: Record<string, string>;
  parents?: Record<string, string>; // a role left unset uses its parent's provider
}
export interface DataSources {
  s2_key_masked: string | null;
  openalex_key_masked: string | null;
  openalex_email: string | null;
  /** The learner's switch for the path builder's web step. */
  path_web_search: boolean;
  /** Whether the provider routed to the path builder has its own web search. */
  web_search: { available: boolean; provider: string; model: string; fallback: boolean; routed: string; chosen: boolean };
  /** The "Search with" choice: a provider id, or null for Automatic. */
  path_web_search_provider: string | null;
  /** Providers you added that have their own web search. */
  web_search_choices: { id: string; name: string; model: string }[];
}
export interface AgentInfo {
  id: string;
  version: number;
  role: string;
  deps: string;
  output: string;
  description: string;
  is_probe: boolean;
  capabilities: string[];
  fixtures: string[];
}
export interface AgentPreview {
  id: string;
  version: number;
  instructions: string;
  user_message: string;
}
export interface Job {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number | null;
  stage: string | null;
  error: string | null;
  result?: Record<string, unknown>;
  events?: { id: string; ts: string; level: string; message: string }[];
}
