/** Expand a path from one of its papers toward a direction (docs/phases/M18.md §18.2). One drawer, mounted once
 * in PathView; the "→ n paths" chip (paper table) and badge (graphs) on the parent. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { DEPTH_LABEL, LINEAGE_MIN, paths, type Expansion, type ExpandPreview, type Path, type PathNode } from "../../lib/paths";
import { useToast } from "../toast";
import { PickList, SkeletonRows } from "../ui/bits";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Label } from "../ui/card";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Pill } from "../ui/pill";
import { Toolbar } from "../ui/toolbar";

/** "→ 1 path", "→ 3 paths". */
export function expandedLabel(n: number): string {
  return `→ ${n} ${n === 1 ? "path" : "paths"}`;
}

/** The expansions "→ n" counts: every one that hasn't failed (the panel lists failed ones too). */
export function expandedCount(xs: Expansion[] | undefined): number {
  return (xs ?? []).filter((x) => x.status !== "failed").length;
}

/** On a paper's row: how many paths were expanded from it. A label, not a control. */
export function ExpandedChip({ n }: { n: number }) {
  if (!n) return null;
  return (
    <Pill tone="acc" outline data-testid="expanded-chip" data-count={n} title="Paths expanded from this paper: see its details">
      {expandedLabel(n)}
    </Pill>
  );
}

/** The same count as a pill on a graph node's top border. `x, y`: the point it hangs from; `align="end"` puts
 * its right edge there (a spine node's top-right corner), `"start"` its left edge (beside a citation dot). */
export function ExpandBadge({ x, y, n, align = "end" }: { x: number; y: number; n: number; align?: "start" | "end" }) {
  if (!n) return null;
  const label = expandedLabel(n);
  const w = 14 + label.length * 6;
  const left = align === "end" ? x - w - 4 : x;
  return (
    <g className="xbadge" data-testid="expand-badge" data-count={n} aria-hidden>
      <rect x={left} y={y - 9.5} width={w} height={19} rx={9.5} />
      <text x={left + 7} y={y + 3.5}>
        {label}
      </text>
    </g>
  );
}

const MIN = 3;
const MAX = 200;
const tidy = (t: string) => t.trim().replace(/\s+/g, " ");

/** The preview for what's typed, asked 350 ms after the last keystroke; a newer keystroke aborts the older
 * request. `null` while nothing has answered for the current text. */
function usePreview(pathId: string, paperId: number, direction: string, topicId: string | null, on: boolean) {
  const [res, setRes] = useState<{ key: string; v: ExpandPreview } | null>(null);
  const key = `${direction}\u0000${topicId ?? ""}`;
  useEffect(() => {
    if (!on || direction.length < MIN || direction.length > MAX) return;
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      paths
        .expandPreview(pathId, { paper_id: paperId, direction, ...(topicId ? { topic_id: topicId } : {}) }, ctrl.signal)
        .then((v) => setRes({ key, v }))
        .catch(() => undefined); // aborted, or the server is down: the build still checks
    }, 350);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [pathId, paperId, direction, topicId, on, key]);
  return res && res.key === key ? res.v : null;
}

export function ExpandDrawer({ p, node, onClose }: { p: Path; node: PathNode | null; onClose: () => void }) {
  return (
    <Drawer open={node !== null} onOpenChange={(v) => !v && onClose()} title="Expand from this paper" description={node ? <From n={node} /> : undefined}>
      {node && <ExpandForm key={node.id} p={p} n={node} onClose={onClose} />}
    </Drawer>
  );
}

function From({ n }: { n: PathNode }) {
  return (
    <>
      From <b className="font-paper">{n.title}</b>
      {n.year ? ` (${n.year})` : ""}
    </>
  );
}

function ExpandForm({ p, n, onClose }: { p: Path; n: PathNode; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [topic, setTopic] = useState<{ id: string; name: string } | null>(null);
  const direction = tidy(text);
  const valid = direction.length >= MIN && direction.length <= MAX;
  const topicId = topic && topic.name === text ? topic.id : null; // editing the text drops the topic
  const ctx = useQuery({ queryKey: ["expand-context", p.id, n.paper_id], queryFn: () => paths.expandContext(p.id, n.paper_id) });
  const sugg = useQuery({ queryKey: ["expand-suggestions", p.id, n.paper_id], queryFn: () => paths.expandSuggestions(p.id, n.paper_id), staleTime: 10 * 60_000, retry: false });
  const pre = usePreview(p.id, n.paper_id, direction, topicId, true);
  const go = useMutation({
    mutationFn: () => paths.expand(p.id, { paper_id: n.paper_id, direction, ...(topicId ? { topic_id: topicId } : {}) }),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["paths"] });
      void qc.invalidateQueries({ queryKey: ["path", p.id] });
      toast(`Building “${r.title}”`);
      onClose();
      void navigate({ to: "/paths/$pathId", params: { pathId: r.id } });
    },
  });
  const state = sugg.isError ? "unreachable" : sugg.data?.state;
  const noLineage = state === "none" || state === "unknown";
  const nothing = pre !== null && pre.checked && pre.complete && pre.new < LINEAGE_MIN;
  const few = pre !== null && pre.checked && pre.short && !nothing;
  const blocked = !valid ? `A direction of ${MIN} to ${MAX} characters` : noLineage ? noLineageText(state) : nothing ? NOTHING : null;
  const c = ctx.data;
  return (
    <div className="flex flex-col gap-4" data-testid="expand-drawer">
      <Field label="Toward what?" htmlFor="expand-dir">
        <input
          id="expand-dir"
          autoFocus
          maxLength={MAX + 20}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="e.g. cross-embodiment transfer"
          autoComplete="off"
          data-testid="expand-direction"
        />
      </Field>
      {state !== "s2" && (
        <div className="flex flex-col gap-1.5" data-testid="expand-suggestions" data-state={sugg.isPending ? "loading" : state}>
          <Label>Topics of the papers citing it</Label>
          {sugg.isPending ? (
            <>
              <SkeletonRows count={3} />
              <span className="text-xs text-muted">Fetching the papers that cite it from OpenAlex… you can type a direction meanwhile.</span>
            </>
          ) : state === "unreachable" ? (
            <span className="text-xs text-muted">Couldn't reach OpenAlex for suggestions. Type a direction above.</span>
          ) : noLineage ? (
            <span className="text-[13px] text-muted" data-testid="expand-no-lineage">
              {noLineageText(state)}
            </span>
          ) : (
            <PickList
              label="Suggested directions"
              items={(sugg.data?.topics ?? []).map((t) => ({ key: t.id, label: t.name, meta: `${t.count} citing papers`, testId: `expand-topic-${t.id}` }))}
              picked={topicId}
              onPick={(id) => {
                const t = sugg.data?.topics.find((x) => x.id === id);
                if (!t) return;
                setTopic(t);
                setText(t.name);
              }}
            />
          )}
        </div>
      )}
      {direction && (
        <div className="flex flex-col gap-1 rounded-[var(--radius-control)] bg-surface-2 px-3 py-2.5 text-[13px]" data-testid="expand-summary">
          <Label>What gets built</Label>
          <span>
            A new path,{" "}
            <b>
              “{c?.seed_short || "…"} → {direction.length > 60 ? `${direction.slice(0, 59).trimEnd()}…` : direction}”
            </b>
            , linked to {p.title}.
          </span>
          <span>Only papers that cite this one, or cite a paper that does (2 steps), kept if they are about {direction}. No general topic search.</span>
          {c && (
            <span data-testid="expand-totals">
              Skipped: the {c.read_total} papers you've read and the {c.parent_total} others already on {c.parent_title}. Depth: {DEPTH_LABEL[c.depth] ?? c.depth}, as {c.parent_title}.
            </span>
          )}
          {pre?.checked && (
            <span data-testid="expand-found" data-new={pre.new} data-complete={pre.complete}>
              Found so far in its lineage: {pre.complete ? "" : "at least "}
              {pre.new} new {pre.new === 1 ? "paper" : "papers"} on this direction ({pre.read} more you've read, {pre.on_parent} more already on {c?.parent_title ?? "this path"}).
            </span>
          )}
          {pre && !pre.checked && (
            <span className="text-muted" data-testid="expand-unchecked">
              Couldn't check its lineage just now. Build path still works; the build looks again.
            </span>
          )}
        </div>
      )}
      {few && (
        <Callout tone="warn" data-testid="expand-few">
          Only {pre.new} new {pre.new === 1 ? "paper" : "papers"} in this paper's citation lineage match “{direction}”. The path will be short; it doesn't pad with other papers.
        </Callout>
      )}
      {nothing && (
        <Callout tone="warn" data-testid="expand-nothing">
          {NOTHING}
        </Callout>
      )}
      <ErrorText error={go.error} testId="expand-error" />
      <Toolbar>
        <Button variant="primary" disabled={Boolean(blocked) || go.isPending} title={blocked ?? undefined} onClick={() => go.mutate()} data-testid="expand-build">
          Build path
        </Button>
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </Toolbar>
    </div>
  );
}

const NOTHING = "No new papers citing this one (2 steps) match that direction. Try a broader one, or a suggestion.";

function noLineageText(state: string | undefined): string {
  return state === "unknown"
    ? "OpenAlex doesn't know this paper, so the papers citing it can't be found. Nothing can be expanded from it."
    : "No papers cite this one in OpenAlex yet, so there's nothing to expand into.";
}
