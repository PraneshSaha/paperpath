/** "Discuss…" (docs/phases/M10.md §10.2): start a discussion about an experiment, a question, or the journal
 * over dates. Picks who joins (default Skeptic and Methodologist), says what the agents are given and the
 * token cap, then opens the discussion. With `lookBack` (M10-4) it starts a Look back: the Reviewer leads
 * and opens with a question; other agents are optional. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { discussions, fmtTokens, useMyAgents, type DiscussionKind } from "../../lib/discussions";
import { useToast } from "../toast";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Toolbar } from "../ui/toolbar";
import { AgentDot } from "./Turns";

const GIVEN: Record<DiscussionKind, string[]> = {
  experiment: ["Title, hypothesis, status and command", "The papers' titles and first sentence", "The file list", "The last 20 journal entries, runs included (status, cost, last log lines)"],
  question: ["The question, its notes and the quote it came from", "The reading path it came from", "Its papers' titles and first sentence"],
  journal: ["Every journal entry in the range, oldest first, runs included", "The papers linked to those entries"],
};

const REVIEWER = "ag-reviewer";
const iso = (d: Date) => d.toISOString().slice(0, 10);
const daysBack = (n: number) => iso(new Date(Date.now() - (n - 1) * 86_400_000));

export function DiscussDrawer({
  open,
  onClose,
  kind,
  experimentId,
  itemId,
  title: t0 = "",
  heading,
  lookBack = false,
}: {
  open: boolean;
  onClose: () => void;
  kind: DiscussionKind;
  experimentId?: string;
  itemId?: string;
  title?: string;
  heading?: string;
  lookBack?: boolean;
}) {
  const label = lookBack ? "Look back" : (heading ?? (kind === "experiment" ? "Discuss this experiment" : kind === "question" ? "Discuss this question" : "Discuss these entries"));
  return (
    <Drawer open={open} onOpenChange={(v) => !v && onClose()} title={label} description={lookBack ? "Review what you did over these dates, with questions rather than answers." : "Your agents talk it through with you. Nothing they say is saved unless you save it."}>
      {open && <Form kind={kind} experimentId={experimentId} itemId={itemId} t0={t0} lookBack={lookBack} onClose={onClose} />}
    </Drawer>
  );
}

function Form({ kind, experimentId, itemId, t0, lookBack, onClose }: { kind: DiscussionKind; experimentId?: string; itemId?: string; t0: string; lookBack: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const ags = useMyAgents();
  const defs = useQuery({ queryKey: ["discussions", "defaults"], queryFn: discussions.defaults });
  const [title, setTitle] = useState(t0);
  const [picked, setPicked] = useState<string[] | null>(null);
  const [range, setRange] = useState<"7" | "30" | "custom">("7");
  const [from, setFrom] = useState(daysBack(7));
  const [to, setTo] = useState(iso(new Date()));
  useEffect(() => {
    if (picked === null && defs.data) setPicked(lookBack ? [] : defs.data.member_ids);
  }, [defs.data, picked, lookBack]);
  useEffect(() => {
    if (range !== "custom") {
      setFrom(daysBack(Number(range)));
      setTo(iso(new Date()));
    }
  }, [range]);
  const chosen = picked ?? [];
  const reviewer = (ags.data?.agents ?? []).find((a) => a.id === REVIEWER);
  const agents = (ags.data?.agents ?? []).filter((a) => (lookBack ? a.id !== REVIEWER : a.id !== REVIEWER || kind === "journal"));
  const start = useMutation({
    mutationFn: () =>
      discussions.create({
        kind,
        member_ids: [...(lookBack ? [REVIEWER] : []), ...agents.filter((a) => chosen.includes(a.id)).map((a) => a.id)],
        preset: lookBack ? "look_back" : undefined,
        experiment_id: experimentId,
        item_id: itemId,
        range_from: kind === "journal" ? from : undefined,
        range_to: kind === "journal" ? to : undefined,
        title: title.trim() || undefined,
      }),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["discussions"] });
      onClose();
      void navigate({ to: "/discussions/$id", params: { id: r.id } });
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't start it"),
  });
  const cap = defs.data?.token_cap ?? ags.data?.token_cap ?? 300_000;
  return (
    <>
      <Field label="Title" htmlFor="ds-title" hint={kind === "journal" ? "Leave empty to name it after the dates." : "Leave empty to use the experiment's or question's own."}>
        <input id="ds-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={lookBack ? "Look back: …" : kind === "journal" ? "Journal, …" : t0 || "What's this discussion about?"} />
      </Field>
      {kind === "journal" && (
        <div className="flex flex-col gap-2">
          <span className="text-[12.5px] font-medium">Entries from</span>
          <Segmented
            label="Range"
            value={range}
            onChange={setRange}
            options={[
              { value: "7", label: "Last 7 days" },
              { value: "30", label: "Last 30 days" },
              { value: "custom", label: "Custom" },
            ]}
          />
          {range === "custom" && (
            <div className="flex flex-wrap gap-2">
              <Field label="From" htmlFor="ds-from">
                <input id="ds-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
              </Field>
              <Field label="To" htmlFor="ds-to">
                <input id="ds-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
              </Field>
            </div>
          )}
        </div>
      )}
      {lookBack && (
        <Callout tone="info">
          The <b>{reviewer?.name ?? "Reviewer"}</b> asks you questions about these entries (what you set out to do, what the runs showed, what changed your mind, what's next) and doesn't lecture. When you're ready, <b>Write it up</b> drafts a journal note for you to edit.
        </Callout>
      )}
      <div className="flex flex-col gap-1">
        <span className="text-[12.5px] font-medium">{lookBack ? "Also invite (optional)" : "Who joins"}</span>
        <div className="flex flex-col overflow-hidden rounded-[var(--radius-control)] border border-line" role="group" aria-label="Who joins">
          {agents.map((a) => (
            <label key={a.id} className="flex cursor-pointer items-start gap-2.5 border-b border-line bg-surface px-3 py-2 text-[13px] last:border-b-0">
              <input type="checkbox" className="mt-1" checked={chosen.includes(a.id)} onChange={(e) => setPicked(e.target.checked ? [...chosen, a.id] : chosen.filter((x) => x !== a.id))} data-agent={a.handle} />
              <AgentDot name={a.name} color={a.color} />
              <span className="flex min-w-0 flex-col">
                <b>{a.name}</b>
                <span className="line-clamp-2 text-xs text-muted">{a.speciality || "No speciality yet."}</span>
              </span>
            </label>
          ))}
        </div>
        <span className="text-xs text-muted">
          They speak in this order. Add or remove agents later; set them up in{" "}
          <Link to="/preferences/agents" className="text-accent hover:underline" onClick={onClose}>
            Preferences → Agents
          </Link>
          .
        </span>
      </div>
      <details className="dtools">
        <summary>▸ What the agents are given</summary>
        <ul>
          {GIVEN[kind].map((g) => (
            <li key={g}>{g}</li>
          ))}
          <li>This conversation; they read more through their tools</li>
        </ul>
      </details>
      <Callout tone="info">This discussion can use up to {fmtTokens(cap)} tokens (Preferences → Agents), tool calls and stopped turns included.</Callout>
      <ErrorText error={start.error} />
      <Toolbar end>
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" disabled={(!lookBack && !chosen.length) || start.isPending} onClick={() => start.mutate()} data-testid="start-discussion">
          {lookBack ? "Start Look back" : "Start discussion"}
        </Button>
      </Toolbar>
    </>
  );
}
