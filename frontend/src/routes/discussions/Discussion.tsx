/** A discussion with your research agents (docs/phases/M10.md §10.2): the transcript, the composer with
 * @mentions and rounds, Stop, members and papers, and the tokens used against the cap. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useFocusOn } from "../../lib/focusBeat";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { X } from "lucide-react";
import { useState } from "react";
import { Composer, type MentionOption } from "../../components/ai/composer";
import { AgentDot, Turns } from "../../components/discussion/Turns";
import { PaperSearch } from "../../components/PaperSearch";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card } from "../../components/ui/card";
import { Drawer } from "../../components/ui/drawer";
import { ErrorText } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { addressed, discussions, fmtTokens, turnsFor, useDiscussion, useMyAgents, type Discussion as D } from "../../lib/discussions";
import { cn } from "../../lib/utils";

export function DiscussionPage() {
  const { id } = useParams({ from: "/discussions/$id" });
  const q = useDiscussion(id);
  useFocusOn({ discussion_id: id }); // counts toward its paper or experiment (M15)
  return (
    <div className="wrap">
      <QueryState pending={q.isPending} error={q.error}>
        {q.data && <Body d={q.data} live={q.live} err={q.streamError} onClearError={q.clearError} />}
      </QueryState>
    </div>
  );
}

function Body({ d, live, onClearError, err }: { d: D; live: Record<string, string>; onClearError: () => void; err: string | null }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [draft, setDraft] = useState("");
  const [rounds, setRounds] = useState(1);
  const [summary, setSummary] = useState(false);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["discussion", d.id] });
  const send = useMutation({
    mutationFn: (text: string) => discussions.send(d.id, text, rounds),
    onMutate: () => onClearError(),
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't send it"),
  });
  const stop = useMutation({ mutationFn: () => discussions.stop(d.id), onSuccess: () => toast("Stopped. The partial turn is kept; the rest won't speak.") });
  const members = d.members.filter((m) => !m.deleted_at);
  const to = addressed(draft, members);
  const k = turnsFor(to.to.length, rounds);
  const spent = d.tokens >= d.token_cap - 2000;
  const writing = d.turns.find((t) => t.status === "running");
  const mentions: MentionOption[] = [
    { handle: "all", label: "@all", hint: "Everyone in this discussion" },
    ...members.map((m) => ({ handle: m.handle, label: m.name, hint: m.speciality.slice(0, 70) })),
  ];
  const toLabel = to.to.length === members.length ? "everyone" : to.to.map((h) => members.find((m) => m.handle === h)?.name).join(", ") || "nobody";
  return (
    <>
      <Header d={d} onSummary={() => setSummary(true)} />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="flex min-w-0 flex-col gap-3.5">
          {d.turns.length === 0 && <p className="m-0 text-[13px] text-muted">Start the discussion: write to everyone, or @mention an agent.</p>}
          <Turns d={d} live={live} />
          {err && (
            <Callout tone="warn">
              <span>{err}</span>
            </Callout>
          )}
          {spent && (
            <Callout tone="warn" title={`This discussion has used its ${fmtTokens(d.token_cap)} tokens.`}>
              <span>
                Raise the limit in{" "}
                <Link to="/preferences/agents" className="text-accent hover:underline">
                  Preferences → Agents
                </Link>{" "}
                (it applies to new discussions), or start a new one.
              </span>
            </Callout>
          )}
          <Composer
            label="Message"
            placeholder={d.preset === "look_back" ? "Answer the Reviewer…" : "Write to everyone, or @mention an agent…"}
            onSend={(t) => send.mutate(t)}
            onStop={() => stop.mutate()}
            running={d.running}
            disabled={spent || !members.length}
            disabledReason={spent ? "The token cap is reached" : "Add an agent first"}
            mentions={mentions}
            onDraft={setDraft}
            footer={
              <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-muted">
                <span data-testid="addressed">
                  {d.running ? (
                    <>{writing?.agent_name ?? "An agent"} is writing…</>
                  ) : to.unknown.length ? (
                    <span className="text-warn">@{to.unknown[0]} isn't in this discussion: add them under Members</span>
                  ) : (
                    <>
                      To: <b className="text-fg">{toLabel}</b>
                    </>
                  )}
                </span>
                <span className="flex-1" />
                <label className="inline-flex items-center gap-1.5">
                  Rounds
                  <select value={rounds} onChange={(e) => setRounds(Number(e.target.value))} disabled={d.running} className="!h-[var(--h-control-sm)] !w-auto" data-testid="rounds">
                    {[1, 2, 3].map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                </label>
                <span data-testid="up-to">
                  up to {k} turn{k === 1 ? "" : "s"}
                </span>
              </div>
            }
          />
          <span className="text-xs text-muted">Enter sends · Shift+Enter for a new line · type @ to mention · with 2–3 rounds the agents answer each other.</span>
        </div>
        <aside className="flex min-w-0 flex-col gap-3">
          <Members d={d} onChange={refresh} />
          <Papers d={d} onChange={refresh} />
          <Tokens d={d} />
          <details className="dtools">
            <summary>▸ What the agents are given</summary>
            <p className="m-0 px-2 pb-2">What this discussion is about ({d.about.label}), its papers' titles, and this conversation. They read more through their tools; none of them can change your journal, experiments, runs or questions.</p>
          </details>
        </aside>
      </div>
      <SummaryDrawer d={d} open={summary} onClose={() => setSummary(false)} />
    </>
  );
}

function Header({ d, onSummary }: { d: D; onSummary: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const [confirm, setConfirm] = useState(false);
  const remove = useMutation({
    mutationFn: () => discussions.remove(d.id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["discussions"] });
      toast("Discussion deleted");
      void navigate(d.experiment_id ? { to: "/journal/$expId", params: { expId: d.experiment_id } } : { to: "/research", search: { view: "discussions" } });
    },
  });
  const hasAgentTurn = d.turns.some((t) => t.speaker === "agent" && t.status === "ok");
  return (
    <header className="flex flex-col gap-1.5">
      <span className="text-[12.5px] text-muted">
        <Link to="/research" search={{ view: "discussions" }} className="text-accent hover:underline">
          Journal
        </Link>
        {" / "}
        {d.preset === "look_back" ? (
          <span>Look back</span>
        ) : d.kind === "experiment" && d.experiment_id && !d.about.removed ? (
          <Link to="/journal/$expId" params={{ expId: d.experiment_id }} className="text-accent hover:underline">
            {d.about.label}
          </Link>
        ) : d.kind === "question" && !d.about.removed ? (
          <Link to="/research" search={d.item_id ? { item: d.item_id } : {}} className="text-accent hover:underline">
            Question
          </Link>
        ) : (
          <span>{d.about.label}</span>
        )}
        {d.preset === "look_back" ? "" : " / discussion"}
      </span>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex min-w-0 flex-wrap items-center gap-2">
          <h1 className="min-w-0">{d.title}</h1>
          {d.counts && (
            <Pill data-testid="counts">
              {d.counts.entries} entr{d.counts.entries === 1 ? "y" : "ies"} · {d.counts.experiments} experiment{d.counts.experiments === 1 ? "" : "s"}
            </Pill>
          )}
        </span>
        <Toolbar>
          <Button size="sm" onClick={onSummary} disabled={!hasAgentTurn || d.running} title={hasAgentTurn ? undefined : "Let the agents answer first"}>
            {d.preset === "look_back" ? "Write it up…" : "Save a summary…"}
          </Button>
          {confirm ? (
            <>
              <span className="text-[13px]">Delete this discussion?</span>
              <Button size="sm" variant="danger" onClick={() => remove.mutate()}>
                Delete
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>
                Keep
              </Button>
            </>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => setConfirm(true)}>
              Delete
            </Button>
          )}
        </Toolbar>
      </div>
      {d.kind === "question" && d.about.label !== d.title && <p className="m-0 text-muted">{d.about.label}</p>}
    </header>
  );
}

function Members({ d, onChange }: { d: D; onChange: () => void }) {
  const ags = useMyAgents();
  const toast = useToast((s) => s.show);
  const set = useMutation({ mutationFn: (ids: string[]) => discussions.members(d.id, ids), onSuccess: onChange, onError: (e) => toast(e instanceof Error ? e.message : "Couldn't change members") });
  const ids = d.members.filter((m) => !m.deleted_at).map((m) => m.id);
  const others = (ags.data?.agents ?? []).filter((a) => !ids.includes(a.id));
  return (
    <Card tight className="gap-2" data-testid="members">
      <h3>Members</h3>
      <div className="flex flex-col gap-1.5">
        {d.members.map((m) => (
          <div key={m.id} className={cn("flex items-center gap-2 text-[13px]", m.deleted_at && "opacity-55")} data-member={m.handle}>
            <AgentDot name={m.name} color={m.color} />
            <span className="min-w-0 flex-1 truncate">
              <b>{m.name}</b> <span className="text-xs text-muted">@{m.handle}</span>
              {!m.model.tools && <span className="block text-xs text-warn">{m.model.label}: without tools</span>}
              {m.deleted_at && <span className="block text-xs text-muted">deleted</span>}
            </span>
            {!m.deleted_at && (
              <Button size="sm" variant="ghost" aria-label={`Remove ${m.name}`} disabled={ids.length <= 1 || d.running} onClick={() => set.mutate(ids.filter((x) => x !== m.id))}>
                <X size={14} />
              </Button>
            )}
          </div>
        ))}
      </div>
      {others.length > 0 && (
        <select aria-label="Add an agent" value="" disabled={d.running} onChange={(e) => e.target.value && set.mutate([...ids, e.target.value])} data-testid="add-member">
          <option value="">+ Add an agent</option>
          {others.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      )}
    </Card>
  );
}

function Papers({ d, onChange }: { d: D; onChange: () => void }) {
  const [adding, setAdding] = useState(false);
  const set = useMutation({ mutationFn: (ids: number[]) => discussions.papers(d.id, ids), onSuccess: () => (setAdding(false), onChange()) });
  const ids = d.papers.map((p) => p.id);
  return (
    <Card tight className="gap-2" data-testid="papers">
      <h3>Papers</h3>
      {d.papers.length === 0 && <span className="text-[12.5px] text-muted">None linked. Agents with "Papers in this discussion" read these in full.</span>}
      <div className="flex flex-wrap gap-1.5">
        {d.papers.map((p) => (
          <span key={p.id} className="inline-flex max-w-full items-center gap-1 rounded-full bg-accent-weak py-0.5 pr-1 pl-2.5 text-[12px] text-accent">
            <Link to="/read/$paperId" params={{ paperId: String(p.id) }} className="min-w-0 truncate hover:underline" title={p.title}>
              {p.title}
            </Link>
            <button type="button" aria-label={`Remove ${p.title}`} className="rounded-full p-0.5 hover:bg-surface" onClick={() => set.mutate(ids.filter((x) => x !== p.id))}>
              <X size={11} />
            </button>
          </span>
        ))}
      </div>
      {adding ? <PaperSearch exclude={ids} onPick={(id) => set.mutate([...ids, id])} error={set.error} /> : (
        <Button size="sm" variant="ghost" className="self-start" onClick={() => setAdding(true)}>
          + Add a paper
        </Button>
      )}
    </Card>
  );
}

function Tokens({ d }: { d: D }) {
  const pct = Math.min(100, (d.tokens / d.token_cap) * 100);
  return (
    <Card tight className="gap-1.5 text-[12.5px]" data-testid="tokens">
      <h3>Tokens</h3>
      <div className={cn("tokbar", pct >= 99 && "full")}>
        <i style={{ width: `${pct}%` }} />
      </div>
      <span>
        {fmtTokens(d.tokens)} of {fmtTokens(d.token_cap)} used
        {d.cost_usd != null && d.cost_usd > 0 && <span className="text-muted"> · about ${d.cost_usd.toFixed(2)} so far</span>}
      </span>
      <span className="text-muted">Counts tool calls, searches and stopped turns too.</span>
    </Card>
  );
}

function SummaryDrawer({ d, open, onClose }: { d: D; open: boolean; onClose: () => void }) {
  return (
    <Drawer
      open={open}
      onOpenChange={(v) => !v && onClose()}
      title={d.preset === "look_back" ? (d.range_from && d.range_to ? `${d.title.replace(/^Look back: /, "")}` : "Write it up") : "Save a summary"}
      description={d.preset === "look_back" ? "Drafted from your answers. Edit it; nothing is saved until you press Save." : "Drafted from the discussion. Edit it; nothing is saved until you press Save."}
    >
      {open && <SummaryForm d={d} onClose={onClose} />}
    </Drawer>
  );
}

function SummaryForm({ d, onClose }: { d: D; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [text, setText] = useState<string | null>(null);
  const draft = useMutation({ mutationFn: () => discussions.summary(d.id), onSuccess: (r) => setText(r.text) });
  const save = useMutation({
    mutationFn: () => discussions.saveSummary(d.id, text ?? ""),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["journal"] });
      toast("Summary saved to the journal");
      onClose();
    },
  });
  if (text === null && !draft.isPending && !draft.isError) draft.mutate();
  return (
    <>
      {text === null ? <p className="m-0 text-[13px] text-muted">{draft.isError ? "" : "Writing a draft…"}</p> : <textarea rows={16} value={text} onChange={(e) => setText(e.target.value)} className="w-full text-[13.5px]" aria-label="Summary" />}
      <ErrorText error={draft.error ?? save.error} />
      <span className="text-xs text-muted">
        Saved as a journal note{d.experiment_id ? " on this experiment" : ""}, marked as {d.preset === "look_back" ? "the write-up" : "a summary"} of “{d.title}”.
      </span>
      <Toolbar end>
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" disabled={!text?.trim() || save.isPending} onClick={() => save.mutate()} data-testid="save-summary">
          Save to journal
        </Button>
      </Toolbar>
    </>
  );
}
