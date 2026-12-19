/** Your research agents and group discussions (docs/phases/M10.md §10.2). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { del, get, patch, post, put } from "./api";
import { useSSE, type BusEvent } from "./sse";

export type ToolGroupId = "journal" | "papers" | "library" | "lookup" | "cited" | "web";

export interface AgentModel {
  provider_id: string | null;
  label: string;
  pinned: boolean;
  tools: boolean;
  subscription: boolean;
}

export interface MyAgent {
  id: string;
  name: string;
  handle: string;
  speciality: string;
  provider_id: string | null;
  tools: ToolGroupId[];
  color: number;
  builtin: boolean;
  hidden: boolean;
  model: AgentModel;
}

export interface ToolGroup {
  id: ToolGroupId;
  label: string;
  reaches: string;
  writes: string;
  network: boolean;
  default: boolean;
  tools: string[];
}

export interface ToolCall {
  tool: string;
  args: string;
  out: string;
  network: boolean;
}

export interface Turn {
  id: string;
  seq: number;
  speaker: "learner" | "agent";
  agent_id: string | null;
  agent_name: string | null;
  model: string | null;
  text: string;
  tools: ToolCall[];
  status: "ok" | "error" | "cancelled" | "running";
  error: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  created_at: string;
  color: number | null;
  handle: string | null;
}

export type DiscussionKind = "experiment" | "question" | "journal";

export interface Member {
  id: string;
  name: string;
  handle: string;
  color: number;
  speciality: string;
  deleted_at: string | null;
  builtin: boolean;
  model: AgentModel;
}

export interface Discussion {
  id: string;
  title: string;
  kind: DiscussionKind;
  experiment_id: string | null;
  item_id: string | null;
  range_from: string | null;
  range_to: string | null;
  preset: string | null;
  token_cap: number;
  about: { label: string; removed: boolean; item_kind?: string | null };
  counts: { entries: number; experiments: number } | null;
  members: Member[];
  papers: { id: number; title: string; year: number | null }[];
  turns: Turn[];
  tokens: number;
  cost_usd: number | null;
  running: boolean;
}

export interface DiscussionRow {
  id: string;
  title: string;
  kind: DiscussionKind;
  preset: string | null;
  experiment_id: string | null;
  item_id: string | null;
  range_from: string | null;
  range_to: string | null;
  updated_at: string;
  turns: number;
  written_up: boolean;
  about: { label: string; removed: boolean };
  members: { id: string; name: string; color: number }[];
  running: boolean;
}

export interface NewDiscussion {
  kind: DiscussionKind;
  member_ids: string[];
  experiment_id?: string;
  item_id?: string;
  range_from?: string;
  range_to?: string;
  title?: string;
  message?: string;
  rounds?: number;
  preset?: "look_back";
}

export type AgentFields = Partial<Pick<MyAgent, "name" | "speciality" | "provider_id" | "tools" | "color">>;

export const agentsApi = {
  mine: () => get<{ agents: MyAgent[]; token_cap: number }>("/agents/mine"),
  tools: () => get<{ groups: ToolGroup[]; web_search: { available: boolean; provider: string; reason: string } }>("/agents/tools"),
  create: (f: AgentFields) => post<MyAgent>("/agents/mine", f),
  update: (id: string, f: AgentFields) => patch<MyAgent>(`/agents/mine/${id}`, f),
  remove: (id: string) => del(`/agents/mine/${id}`),
};

export const discussions = {
  list: (q: { experiment_id?: string; item_id?: string; paper_id?: number; kind?: DiscussionKind } = {}) => {
    const s = new URLSearchParams(Object.entries(q).filter(([, v]) => v != null).map(([k, v]) => [k, String(v)])).toString();
    return get<{ discussions: DiscussionRow[] }>(`/discussions${s ? `?${s}` : ""}`);
  },
  defaults: () => get<{ member_ids: string[]; range_from: string; range_to: string; token_cap: number }>("/discussions/defaults"),
  get: (id: string) => get<Discussion>(`/discussions/${id}`),
  create: (b: NewDiscussion) => post<{ id: string }>("/discussions", b),
  rename: (id: string, title: string) => patch(`/discussions/${id}`, { title }),
  remove: (id: string) => del(`/discussions/${id}`),
  send: (id: string, text: string, rounds: number) => post<{ speakers: string[]; not_members: string[] }>(`/discussions/${id}/messages`, { text, rounds }),
  stop: (id: string) => post<{ stopped: boolean }>(`/discussions/${id}/stop`),
  members: (id: string, ids: string[]) => put(`/discussions/${id}/members`, { ids }),
  papers: (id: string, ids: number[]) => put(`/discussions/${id}/papers`, { ids }),
  toJournal: (id: string, turnId: string) => post<{ id: string }>(`/discussions/${id}/turns/${turnId}/to-journal`),
  summary: (id: string) => post<{ text: string }>(`/discussions/${id}/summary`),
  saveSummary: (id: string, text: string) => post<{ id: string }>(`/discussions/${id}/summary/save`, { text }),
};

export function useMyAgents() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["agents", "mine"], queryFn: agentsApi.mine });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["agents", "mine"] }), ["agents.changed"]);
  return q;
}

export function useDiscussions(q: Parameters<typeof discussions.list>[0] = {}) {
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ["discussions", q], queryFn: () => discussions.list(q) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["discussions"] }), ["discussion.changed"]);
  return query;
}

/** One discussion, kept live: turns arrive as `discussion.turn`, the text being written as `discussion.delta`. */
export function useDiscussion(id: string) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["discussion", id], queryFn: () => discussions.get(id) });
  const [live, setLive] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  useSSE(
    (e: BusEvent) => {
      const d = e as BusEvent & { discussion_id?: string; turn_id?: string; text?: string; turn?: Turn; message?: string; running?: boolean; tokens?: number };
      if (d.discussion_id !== id) return;
      if (e.type === "discussion.delta" && d.turn_id) {
        const tid = d.turn_id;
        setLive((m) => ({ ...m, [tid]: (m[tid] ?? "") + (d.text ?? "") }));
      } else if (e.type === "discussion.turn" && d.turn) {
        const t = d.turn;
        if (t.speaker === "learner") setError(null);
        qc.setQueryData<Discussion>(["discussion", id], (old) => {
          if (!old) return old;
          const turns = old.turns.some((x) => x.id === t.id) ? old.turns.map((x) => (x.id === t.id ? t : x)) : [...old.turns, t];
          return { ...old, turns, tokens: d.tokens ?? old.tokens };
        });
        if (t.status !== "running") setLive((m) => {
          const { [t.id]: _gone, ...rest } = m;
          return rest;
        });
      } else if (e.type === "discussion.changed") {
        void qc.invalidateQueries({ queryKey: ["discussion", id] });
        void qc.invalidateQueries({ queryKey: ["discussions"] });
      } else if (e.type === "discussion.error") {
        setError(d.message ?? "Something went wrong.");
      }
    },
    ["discussion.delta", "discussion.turn", "discussion.changed", "discussion.error"],
  );
  return { ...q, live, streamError: error, clearError: () => setError(null) };
}

/** Who a draft goes to: everyone with no mention (or @all), else the mentioned members in member order. */
export function addressed(draft: string, members: Pick<Member, "handle" | "deleted_at">[]): { to: string[]; unknown: string[] } {
  const live = members.filter((m) => !m.deleted_at);
  const hs = [...draft.matchAll(/(?<![\w@])@([A-Za-z0-9]+)/g)].map((m) => m[1].toLowerCase());
  if (!hs.length || hs.includes("all")) return { to: live.map((m) => m.handle), unknown: [] };
  const known = new Set(live.map((m) => m.handle));
  return { to: live.filter((m) => hs.includes(m.handle)).map((m) => m.handle), unknown: [...new Set(hs)].filter((h) => !known.has(h)) };
}

export const MAX_TURNS = 12;

export function turnsFor(speakers: number, rounds: number): number {
  return Math.min(MAX_TURNS, speakers * rounds);
}

export function fmtTokens(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 100_000 ? 0 : 1)}k` : String(n);
}

export const agentColor = (c: number | null | undefined) => `var(--agent-${c && c >= 1 && c <= 8 ? c : 1})`;
