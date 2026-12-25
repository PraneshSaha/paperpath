/** One journal entry (a note, or a finished run read live) and the note composer: shared by the Journal page
 * and an experiment's page (docs/phases/M9a.md §9.2). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { duration, journal, type Entry } from "../../lib/journal";
import { money, runnerLabel, type RunnerKind } from "../../lib/runners";
import { cn } from "../../lib/utils";
import { PaperSearch } from "../PaperSearch";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";
import { Pill, type Tone } from "../ui/pill";
import { Toolbar } from "../ui/toolbar";
import { MetricList } from "../research/Metrics";

export const RUN_TONE: Record<string, Tone> = { succeeded: "good", failed: "bad", timed_out: "bad", cancelled: "warn", running: "acc", provisioning: "acc", queued: "neutral" };
export const RUN_LABEL: Record<string, string> = { succeeded: "succeeded", timed_out: "hit its time limit", cancelled: "stopped", provisioning: "starting" };

function useRefresh() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: ["journal"] });
}

const SESSION_END: Record<string, string> = {
  stopped: "stopped",
  idle: "stopped: idle",
  deadline: "stopped: time limit",
  lost: "kernel lost",
  crashed: "kernel stopped unexpectedly",
};

export const VERDICT_TONE: Record<string, Tone> = { supported: "good", refuted: "bad", mixed: "warn", inconclusive: "neutral" };

export function EntryItem({ e, showExperiment = true }: { e: Entry; showExperiment?: boolean }) {
  return e.kind === "finding" && e.finding ? <FindingEntry e={e} showExperiment={showExperiment} /> : <RecordEntry e={e} showExperiment={showExperiment} />;
}

/** A finding in the timeline (M11): read-only here; it's edited on its question. */
function FindingEntry({ e, showExperiment }: { e: Entry; showExperiment: boolean }) {
  const f = e.finding!;
  const at = new Date(e.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return (
    <article className="journal-entry" data-testid="journal-entry" data-kind="finding">
      <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-muted">
        <span className="tabular-nums">{at}</span>
        <Pill tone={VERDICT_TONE[f.verdict]}>{f.verdict}</Pill>
        {f.answers && <span>answers it</span>}
        {showExperiment && f.experiment && (f.experiment.removed ? <span>{f.experiment.title} (removed)</span> : (
          <Link to="/journal/$expId" params={{ expId: f.experiment.id }} className="text-accent hover:underline">
            {f.experiment.title}
          </Link>
        ))}
      </div>
      <p className="m-0 text-[13px] text-muted">On: {f.item.text}</p>
      <p className="m-0 whitespace-pre-wrap">{f.body}</p>
      <MetricList metrics={f.metrics} />
    </article>
  );
}

function RecordEntry({ e, showExperiment }: { e: Entry; showExperiment: boolean }) {
  const refresh = useRefresh();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(e.body);
  const [confirm, setConfirm] = useState(false);
  const save = useMutation({ mutationFn: () => journal.editEntry(e.id, text), onSuccess: () => (setEditing(false), refresh()) });
  const remove = useMutation({ mutationFn: () => journal.deleteEntry(e.id), onSuccess: refresh });
  const r = e.run;
  const ns = e.session;
  const at = new Date(e.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return (
    <article className={cn("journal-entry", (r || ns) && "is-run")} data-testid="journal-entry" data-kind={e.kind}>
      <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-muted">
        <span className="tabular-nums">{at}</span>
        {showExperiment && e.experiment && (
          <Link to="/journal/$expId" params={{ expId: e.experiment.id }} className="text-accent hover:underline">
            {e.experiment.title}
          </Link>
        )}
        {!e.experiment && <Pill>note</Pill>}
        {e.paper && (
          <Link to="/read/$paperId" params={{ paperId: String(e.paper.id) }} className="hover:underline">
            {e.paper.title}
          </Link>
        )}
        {r && (
          <>
            <Pill tone={RUN_TONE[r.status] ?? "neutral"}>run {RUN_LABEL[r.status] ?? r.status}</Pill>
            <span>
              {r.runner_kind ? runnerLabel({ kind: r.runner_kind as RunnerKind, name: r.runner ?? "" }) : (r.runner ?? "")}
              {r.seconds != null && ` · ${duration(r.seconds)}`}
              {r.cost ? ` · ${money(r.cost)}` : ""}
            </span>
          </>
        )}
      </div>
      {ns && (
        <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-muted" data-testid="entry-session">
          <Pill tone="acc">notebook</Pill>
          {e.experiment ? (
            <Link to="/journal/$expId/files" params={{ expId: e.experiment.id }} search={{ path: ns.notebook }} className="font-mono text-fg hover:underline">
              {ns.notebook}
            </Link>
          ) : (
            <b className="font-mono text-fg">{ns.notebook}</b>
          )}
          <span>
            {ns.runner_kind ? runnerLabel({ kind: ns.runner_kind as RunnerKind, name: ns.runner ?? "" }) : ""}
            {ns.machine ? ` · ${ns.machine}` : ""}
          </span>
          {ns.ended_at && <span>{duration((new Date(ns.ended_at).getTime() - new Date(ns.started_at).getTime()) / 1000)}</span>}
          {ns.cost ? <span>{money(ns.cost)}</span> : null}
          <Pill tone={ns.end_reason === "lost" || ns.end_reason === "crashed" ? "warn" : "neutral"}>{SESSION_END[ns.end_reason ?? ""] ?? ns.end_reason ?? "ended"}</Pill>
          <span>
            · ran {ns.cells} cell{ns.cells === 1 ? "" : "s"}
            {ns.errors ? ` (${ns.errors} error${ns.errors === 1 ? "" : "s"})` : ""}
          </span>
          {ns.pulled && ns.pulled.length > 0 && (
            <span data-testid="entry-pulled">
              · outputs/ pulled: {ns.pulled.slice(0, 4).join(", ")}
              {ns.pulled.length > 4 ? ` and ${ns.pulled.length - 4} more` : ""}
            </span>
          )}
          {ns.pulled === null && <span>· outputs/ couldn't be pulled</span>}
        </div>
      )}
      {r && <MetricList metrics={r.metrics} />}
      {r && (r.log_tail.length > 0 || r.error) && (
        <pre className="console !min-h-0 max-h-[160px] overflow-auto text-[12px]" data-testid="entry-log">
          {r.log_tail.length ? r.log_tail.join("\n") : r.error}
        </pre>
      )}
      {editing ? (
        <div className="flex flex-col gap-1.5">
          <textarea aria-label="Entry" rows={3} value={text} onChange={(x) => setText(x.target.value)} autoFocus placeholder={r ? "What this run shows…" : ns ? "What this session showed…" : undefined} />
          <Toolbar end>
            <Button size="sm" variant="ghost" onClick={() => (setEditing(false), setText(e.body))}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" onClick={() => save.mutate()} disabled={save.isPending || (!r && !ns && !text.trim())}>
              Save
            </Button>
          </Toolbar>
        </div>
      ) : e.body ? (
        <p className="m-0 whitespace-pre-wrap text-[14px]">{e.body}</p>
      ) : null}
      {!editing && (
        <div className="flex flex-wrap gap-1.5">
          {(r || ns) && !e.body ? (
            <Button size="sm" variant="ghost" onClick={() => setEditing(true)} data-testid="entry-annotate">
              + Add what this shows
            </Button>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
          )}
          {!r &&
            !ns &&
            (confirm ? (
              <>
                <Button size="sm" variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>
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
            ))}
        </div>
      )}
      <ErrorText error={save.error ?? remove.error} />
    </article>
  );
}

/** A note: on this experiment, or (on the Journal page) free, optionally about a paper. */
export function Composer({ experimentId, placeholder }: { experimentId?: string; placeholder: string }) {
  const refresh = useRefresh();
  const toast = useToast((s) => s.show);
  const [body, setBody] = useState("");
  const [paper, setPaper] = useState<{ id: number; title: string } | null>(null);
  const [finding, setFinding] = useState(false);
  const add = useMutation({
    mutationFn: () => journal.addNote({ body: body.trim(), experiment_id: experimentId, paper_id: paper?.id }),
    onSuccess: () => {
      setBody("");
      setPaper(null);
      refresh();
      toast("Added to the journal");
    },
  });
  return (
    <div className="flex flex-col gap-1.5" data-testid="journal-composer">
      <textarea aria-label="New entry" rows={experimentId ? 3 : 2} value={body} onChange={(e) => setBody(e.target.value)} placeholder={placeholder} />
      {finding && <PaperSearch onPick={(id, title) => (setPaper({ id, title }), setFinding(false))} />}
      <Toolbar end>
        {!experimentId &&
          (paper ? (
            <Pill wrap>
              {paper.title}
              <button type="button" aria-label="No paper" className="text-muted hover:text-fg" onClick={() => setPaper(null)}>
                ×
              </button>
            </Pill>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => setFinding((v) => !v)}>
              About a paper…
            </Button>
          ))}
        <Button size="sm" variant={experimentId ? "primary" : "default"} onClick={() => add.mutate()} disabled={!body.trim() || add.isPending} data-testid="journal-add">
          {experimentId ? "Add entry" : "Add note"}
        </Button>
      </Toolbar>
      <ErrorText error={add.error} />
    </div>
  );
}
