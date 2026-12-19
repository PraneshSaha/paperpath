/** A discussion's transcript (docs/phases/M10.md §10.2): the learner on the right, agents on the left in
 * their colour, each agent turn with its tool calls (outbound ones marked) and three ways to keep it:
 * Save to journal, New question (quote kept), New experiment (title and hypothesis only). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { agentColor, discussions, fmtTokens, type Discussion, type Turn } from "../../lib/discussions";
import { bank } from "../../lib/passes";
import { Markdown, StreamingText } from "../ai/markdown";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Pill } from "../ui/pill";
import { Popover, anchorOf, type Anchor } from "../ui/popover";

export function AgentDot({ name, color, size }: { name: string; color: number | null | undefined; size?: number }) {
  return (
    <span className="av-dot" style={{ background: agentColor(color), ...(size ? { width: size, height: size, fontSize: size / 2 } : {}) }} aria-hidden>
      {(name || "?")[0].toUpperCase()}
    </span>
  );
}

export function Faces({ members }: { members: { id: string; name: string; color: number }[] }) {
  return (
    <span className="faces" title={members.map((m) => m.name).join(", ")}>
      {members.map((m) => (
        <AgentDot key={m.id} name={m.name} color={m.color} />
      ))}
    </span>
  );
}

/** The first sentence, as a starting point for a question or an experiment's title. */
export function firstSentence(md: string, max = 200): string {
  const t = md.replace(/[*_`#>]/g, "").replace(/\s+/g, " ").trim();
  const m = /^(.{8,}?[.?!])(\s|$)/.exec(t);
  const s = (m ? m[1] : t).slice(0, max);
  return s.length < t.length && !m ? `${s}…` : s;
}

export function Turns({ d, live }: { d: Discussion; live: Record<string, string> }) {
  const [exp, setExp] = useState<Turn | null>(null);
  return (
    <div className="flex flex-col gap-3" aria-live="polite" data-testid="transcript">
      {d.turns.map((t) => (t.speaker === "learner" ? <LearnerTurn key={t.id} t={t} /> : <AgentTurn key={t.id} d={d} t={t} live={live[t.id]} onExperiment={() => setExp(t)} />))}
      <StartExperimentDrawer
        open={Boolean(exp)}
        onClose={() => setExp(null)}
        prefill={exp ? { title: firstSentence(exp.text, 120).replace(/[.?!…]$/, ""), hypothesis: exp.text.slice(0, 1500), papers: d.papers, from: `${exp.agent_name} in “${d.title}”` } : undefined}
      />
    </div>
  );
}

function LearnerTurn({ t }: { t: Turn }) {
  return (
    <div className="dturn me" data-turn={t.id} data-speaker="learner">
      <div className="bub">
        <div className="hd">
          <b>You</b>
        </div>
        <div className="whitespace-pre-wrap">{t.text}</div>
      </div>
    </div>
  );
}

function AgentTurn({ d, t, live, onExperiment }: { d: Discussion; t: Turn; live?: string; onExperiment: () => void }) {
  const running = t.status === "running";
  const text = running ? (live ?? "") : t.text;
  const tokens = (t.input_tokens ?? 0) + (t.output_tokens ?? 0);
  const sent = t.tools.filter((x) => x.network).length;
  return (
    <div className="dturn" style={{ ["--c" as string]: agentColor(t.color) }} data-turn={t.id} data-speaker={t.agent_name ?? ""} data-status={t.status}>
      <AgentDot name={t.agent_name ?? "?"} color={t.color} />
      <div className="bub">
        <div className="hd">
          <b>{t.agent_name}</b>
          {t.model && <span>{t.model}</span>}
          {tokens > 0 && <span>{fmtTokens(tokens)} tokens</span>}
          {t.cost_usd != null && t.cost_usd > 0 && <span>${t.cost_usd.toFixed(3)}</span>}
          {t.status === "cancelled" && <Pill tone="warn">stopped</Pill>}
          {t.status === "error" && <Pill tone="bad">didn't answer</Pill>}
        </div>
        {t.status === "error" ? <span className="text-[13px] text-bad">{t.error}</span> : running ? <StreamingText text={text} streaming /> : text ? <Markdown>{text}</Markdown> : <span className="text-[13px] text-muted">(nothing written before it stopped)</span>}
        {t.tools.length > 0 && (
          <details className="dtools" data-testid="tool-calls">
            <summary>
              ▸ {t.tools.length} tool call{t.tools.length > 1 ? "s" : ""}
              {sent > 0 && (
                <>
                  {" · "}
                  <span className="out">{sent} sent out</span>
                </>
              )}
            </summary>
            <ul>
              {t.tools.map((x, i) => (
                <li key={i}>
                  <span className="font-mono">{x.tool}</span>({x.args}){x.out ? ` → ${x.out}` : ""}
                  {x.network && <span className="out"> (left this machine)</span>}
                </li>
              ))}
            </ul>
          </details>
        )}
        {!running && t.status !== "error" && t.text.trim() && <TurnActions d={d} t={t} onExperiment={onExperiment} />}
      </div>
    </div>
  );
}

function TurnActions({ d, t, onExperiment }: { d: Discussion; t: Turn; onExperiment: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [ask, setAsk] = useState<Anchor | null>(null);
  const save = useMutation({
    mutationFn: () => discussions.toJournal(d.id, t.id),
    onSuccess: () => {
      toast(`Saved to the journal, from ${t.agent_name}`);
      void qc.invalidateQueries({ queryKey: ["journal"] });
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't save it"),
  });
  return (
    <div className="flex flex-wrap gap-1">
      <Button size="sm" variant="ghost" onClick={() => save.mutate()} disabled={save.isPending} data-act="to-journal">
        Save to journal
      </Button>
      <Button size="sm" variant="ghost" onClick={(e) => setAsk(anchorOf(e.currentTarget))} data-act="new-question">
        New question
      </Button>
      <Button size="sm" variant="ghost" onClick={onExperiment} data-act="new-experiment">
        New experiment
      </Button>
      {ask && <NewQuestion anchor={ask} d={d} t={t} onClose={() => setAsk(null)} />}
    </div>
  );
}

function NewQuestion({ anchor, d, t, onClose }: { anchor: Anchor; d: Discussion; t: Turn; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [text, setText] = useState(firstSentence(t.text));
  const add = useMutation({
    mutationFn: () => bank.create({ kind: "question", text, source_key: `ds:${d.id}`, source_quote: t.text.slice(0, 2000), paper_ids: d.papers.map((p) => p.id).slice(0, 20) }),
    onSuccess: () => {
      toast("Added to Questions, with the turn quoted");
      void qc.invalidateQueries({ queryKey: ["bank"] });
      onClose();
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't add it"),
  });
  return (
    <Popover anchor={anchor} onClose={onClose} label="New question" width={340}>
      <label className="text-[12.5px] font-semibold" htmlFor={`nq-${t.id}`}>
        New question
      </label>
      <textarea id={`nq-${t.id}`} rows={3} value={text} onChange={(e) => setText(e.target.value)} className="w-full" />
      <span className="text-xs text-muted">The whole turn is kept as its quote, from {t.agent_name}.</span>
      <Button size="sm" variant="primary" className="self-start" disabled={!text.trim() || add.isPending} onClick={() => add.mutate()}>
        Add to Questions
      </Button>
    </Popover>
  );
}
