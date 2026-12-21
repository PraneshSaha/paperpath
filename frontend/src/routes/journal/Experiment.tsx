/** An experiment (docs/phases/M9a.md §9.2): its folder's files in the editor, Run (command, runner, time
 * limit) on this Mac or an SSH host, its runs, and its journal. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { DiscussDrawer } from "../../components/discussion/DiscussDrawer";
import { DiscussionList } from "../../components/discussion/DiscussionList";
import { EnvConfirm } from "../../components/impl/EnvConfirm";
import { Composer, EntryItem, RUN_LABEL, RUN_TONE } from "../../components/journal/Entry";
import { FindingDrawer, type FindingTarget } from "../../components/research/FindingForm";
import { MetricList } from "../../components/research/Metrics";
import { QuestionsUnderTest } from "../../components/research/QuestionsUnderTest";
import { PaperSearch } from "../../components/PaperSearch";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { impl, useLiveLog } from "../../lib/impl";
import { notebooks } from "../../lib/notebooks";
import { duration, EXPERIMENT_STATUSES, journal, limitLabel, TIME_LIMITS, type ContinueFrom, type Experiment, type ExperimentStatus } from "../../lib/journal";
import { ExperimentVolumes, RunVolumes } from "../../components/volumes/ExperimentVolumes";
import { shortTitle } from "../../lib/onward";
import { isPaid, machineSummary, money, PROVIDER_NAME, runnerLabel, useRunners, type Machine, type Provider, type RunnerKind } from "../../lib/runners";
import { MachinePicker, useMachineQuote } from "../../components/impl/MachinePicker";
import { Drawer } from "../../components/ui/drawer";
import { PaidConfirmDrawer, usableRunners } from "../../components/impl/RunnerPicker";
import type { PaidConfirm } from "../../lib/impl";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";

const CodeEditor = lazy(() => import("../../components/impl/CodeEditor"));
const LIVE = ["queued", "provisioning", "running"];

export function ExperimentPage() {
  const { expId } = useParams({ from: "/journal/$expId" });
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["journal", "experiment", expId], queryFn: () => journal.get(expId) });
  useSSE((e) => {
    if (e.experiment_id === expId || e.type === "impl.env") void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] });
    if (e.experiment_id === expId) void qc.invalidateQueries({ queryKey: ["journal", "entries", "exp", expId] });
  }, ["journal.changed", "impl.changed", "impl.env"]);
  return (
    <div className="wrap">
      <QueryState pending={q.isPending} error={q.error}>
        {q.data && <Body e={q.data} />}
      </QueryState>
    </div>
  );
}

function Body({ e }: { e: Experiment }) {
  const qc = useQueryClient();
  const refresh = () => void qc.invalidateQueries({ queryKey: ["journal"] });
  const update = useMutation({ mutationFn: (b: Parameters<typeof journal.update>[1]) => journal.update(e.id, b), onSuccess: refresh });
  const ents = useQuery({ queryKey: ["journal", "entries", "exp", e.id], queryFn: () => journal.entries({ experiment_id: e.id }) });
  const [recording, setRecording] = useState<FindingTarget | null>(null);
  const [cont, setCont] = useState<ContinueFrom | null>(null);
  const recordRun = (runId: string) => setRecording({ candidates: e.items, itemIds: e.items.length === 1 ? [e.items[0].id] : [], experiment: { id: e.id, runs: e.runs }, runId });
  return (
    <>
      <Header e={e} onStatus={(s) => update.mutate({ status: s })} />
      <ErrorText error={update.error} />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="flex min-w-0 flex-col gap-4">
          <QuestionsUnderTest e={e} onRecord={setRecording} />
          <Files e={e} />
          <Card className="min-w-0" data-testid="experiment-journal">
            <h2>Journal for this experiment</h2>
            <Composer experimentId={e.id} placeholder="What you did, what you saw, what it means…" />
            <QueryState pending={ents.isPending} error={ents.error}>
              {ents.data?.entries.length ? (
                <div className="flex flex-col gap-3.5">
                  {ents.data.entries.map((x) => (
                    <EntryItem key={x.id} e={x} showExperiment={false} />
                  ))}
                </div>
              ) : (
                <p className="m-0 text-[13px] text-muted">No entries yet. Notes and finished runs show up here.</p>
              )}
            </QueryState>
          </Card>
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <RunCard e={e} cont={cont} onCont={setCont} />
          <ExperimentVolumes e={e} />
          <Runs e={e} onRecord={e.items.length ? recordRun : undefined} onContinue={setCont} />
          <Card className="min-w-0 gap-2" data-testid="experiment-discussions">
            <h2>Discussions</h2>
            <DiscussionList filter={{ experiment_id: e.id }} showAbout={false} empty="None yet. “Discuss…” asks your agents about this experiment." />
          </Card>
        </div>
      </div>
      <FindingDrawer target={recording} onClose={() => setRecording(null)} />
    </>
  );
}

function Header({ e, onStatus }: { e: Experiment; onStatus: (s: ExperimentStatus) => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const navigate = useNavigate();
  const [linking, setLinking] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [discuss, setDiscuss] = useState(false);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["journal"] });
  const link = useMutation({ mutationFn: ({ id, on }: { id: number; on: boolean }) => journal.link(e.id, id, on), onSuccess: () => (setLinking(false), refresh()) });
  const open = useMutation({ mutationFn: () => journal.open(e.id) });
  const exp = useMutation({ mutationFn: () => journal.exportMd(e.id, e.title), onSuccess: (name) => toast(`Saved ${name}`) });
  const remove = useMutation({
    mutationFn: () => journal.remove(e.id),
    onSuccess: (r) => {
      refresh();
      toast(r.moved_to ? `Removed. Its folder was moved to ${r.moved_to}` : "Removed");
      void navigate({ to: "/research", search: { view: "journal" } });
    },
  });
  return (
    <header className="flex flex-col gap-1.5">
      <span className="text-[12.5px] text-muted">
        <Link to="/research" search={{ view: "journal" }} className="text-accent hover:underline">
          Research
        </Link>{" "}
        / experiment
      </span>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h1 className="min-w-0">{e.title}</h1>
          <select aria-label="Status" value={e.status} onChange={(x) => onStatus(x.target.value as ExperimentStatus)} className="!w-auto" data-testid="experiment-status">
            {EXPERIMENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
        <Toolbar>
          <Button size="sm" variant="primary" onClick={() => setDiscuss(true)} data-testid="discuss-experiment">
            Discuss…
          </Button>
          <DiscussDrawer open={discuss} onClose={() => setDiscuss(false)} kind="experiment" experimentId={e.id} title={e.title} />
          <Button size="sm" variant="ghost" onClick={() => open.mutate()} title={e.folder}>
            Open folder
          </Button>
          <Button size="sm" variant="ghost" onClick={() => exp.mutate()} disabled={exp.isPending} data-testid="experiment-export">
            Export Markdown
          </Button>
          {confirm ? (
            <>
              <Button size="sm" variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending} data-testid="experiment-remove-confirm">
                Remove
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>
                Keep
              </Button>
            </>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => setConfirm(true)} disabled={Boolean(e.live_run)} title={e.live_run ? "Stop the run first" : "The folder is moved aside, not deleted"}>
              Remove…
            </Button>
          )}
        </Toolbar>
      </div>
      {e.hypothesis && <p className="m-0 max-w-[75ch] text-muted">{e.hypothesis}</p>}
      <div className="flex flex-wrap items-center gap-1.5">
        {e.papers.map((p) => (
          <Pill key={p.id} wrap className="max-w-full">
            <Link to="/read/$paperId" params={{ paperId: String(p.id) }} className="hover:underline">
              {shortTitle(p.title)}
            </Link>
            <button type="button" aria-label={`Unlink ${p.title}`} className="text-muted hover:text-fg" onClick={() => link.mutate({ id: p.id, on: false })}>
              ×
            </button>
          </Pill>
        ))}
        <Button size="sm" variant="ghost" onClick={() => setLinking((v) => !v)}>
          + Link paper
        </Button>
      </div>
      {linking && <PaperSearch onPick={(id) => link.mutate({ id, on: true })} exclude={e.papers.map((p) => p.id)} error={link.error} />}
      <ErrorText error={open.error ?? exp.error ?? remove.error} />
    </header>
  );
}

function Files({ e }: { e: Experiment }) {
  const qc = useQueryClient();
  const editable = e.files.filter((f) => f.editable);
  const [file, setFile] = useState(editable.find((f) => f.path === "main.py")?.path ?? editable[0]?.path ?? "");
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const body = useQuery({ queryKey: ["journal", "file", e.id, file], queryFn: () => journal.readFile(e.id, file), enabled: Boolean(file), staleTime: Infinity });
  const [text, setText] = useState<string | null>(null);
  const [saved, setSaved] = useState<"saved" | "saving" | "error" | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => setText(null), [file]);
  const write = useMutation({
    mutationFn: (v: { path: string; text: string }) => journal.writeFile(e.id, v.path, v.text),
    onMutate: () => setSaved("saving"),
    onSuccess: (_r, v) => {
      setSaved("saved");
      qc.setQueryData(["journal", "file", e.id, v.path], { path: v.path, text: v.text });
      if (v.path === "requirements.txt") void qc.invalidateQueries({ queryKey: ["journal", "experiment", e.id] });
    },
    onError: () => setSaved("error"),
  });
  const create = useMutation({
    mutationFn: (path: string) => journal.writeFile(e.id, path, ""),
    onSuccess: (_r, path) => {
      setAdding(false);
      setName("");
      setFile(path);
      void qc.invalidateQueries({ queryKey: ["journal", "experiment", e.id] });
    },
  });
  const onChange = (v: string) => {
    setText(v);
    window.clearTimeout(timer.current);
    const path = file;
    timer.current = window.setTimeout(() => write.mutate({ path, text: v }), 600);
  };
  const shown = text ?? body.data?.text ?? "";
  const notebooksList = e.files.filter((f) => f.notebook);
  const others = e.files.filter((f) => !f.editable && !f.notebook);
  const navigate = useNavigate();
  const newNb = useMutation({
    mutationFn: () => notebooks.create(e.id),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["journal", "experiment", e.id] });
      void navigate({ to: "/journal/$expId/nb", params: { expId: e.id }, search: { path: r.path } });
    },
  });
  return (
    <Card className="min-w-0" data-testid="experiment-files">
      <div className="flex min-w-0 flex-col gap-0.5">
        <h2>Files</h2>
        <span className="block min-w-0 truncate font-mono text-[12px] text-muted" title={e.folder} data-testid="experiment-folder">
          {e.folder.replace(/^.*\/\.paperpath\//, "~/.paperpath/")}/
        </span>
      </div>
      <div className="grid gap-2.5 sm:grid-cols-[180px_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-1.5">
          <ul aria-label="Files" className="m-0 flex list-none flex-col overflow-hidden rounded-[var(--radius-control)] border border-line p-0">
            {editable.map((f) => (
              <li key={f.path}>
                <button
                  type="button"
                  className={cn("block w-full truncate border-b border-line px-2.5 py-1.5 text-left font-mono text-[12.5px] last:border-b-0", f.path === file ? "bg-accent-weak text-accent" : "bg-surface hover:bg-surface-2")}
                  onClick={() => setFile(f.path)}
                  aria-current={f.path === file ? "true" : undefined}
                >
                  {f.path}
                </button>
              </li>
            ))}
            {notebooksList.map((f) => (
              <li key={f.path}>
                <Link
                  to="/journal/$expId/nb"
                  params={{ expId: e.id }}
                  search={{ path: f.path }}
                  className="block truncate border-b border-line bg-surface px-2.5 py-1.5 font-mono text-[12.5px] hover:bg-surface-2 last:border-b-0"
                  data-testid="nb-link"
                >
                  {f.path} <span className="font-sans text-[11px] text-muted">notebook ↗</span>
                </Link>
              </li>
            ))}
            {others.map((f) => (
              <li key={f.path} className="truncate border-b border-line px-2.5 py-1.5 font-mono text-[12.5px] text-muted last:border-b-0" title="Not opened here (binary, large or not a text type)">
                {f.path}
              </li>
            ))}
          </ul>
          {adding ? (
            <form className="flex flex-col gap-1" onSubmit={(x) => (x.preventDefault(), name.trim() && create.mutate(name.trim()))}>
              <input aria-label="New file name" value={name} onChange={(x) => setName(x.target.value)} placeholder="utils.py" autoFocus />
              <ErrorText error={create.error} />
            </form>
          ) : (
            <div className="flex flex-wrap gap-1">
              <Button size="sm" variant="ghost" onClick={() => setAdding(true)}>
                + New file
              </Button>
              <Button size="sm" variant="ghost" onClick={() => newNb.mutate()} disabled={newNb.isPending} data-testid="new-notebook">
                + Notebook
              </Button>
            </div>
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-1.5">
          <div className="h-[340px] overflow-hidden rounded-[var(--radius-control)] border border-line">
            {file ? (
              <QueryState pending={body.isPending} error={body.error}>
                <Suspense fallback={<div className="p-3 text-[13px] text-muted">Loading the editor…</div>}>
                  <CodeEditor path={`exp/${e.id}/${file}`} value={shown} onChange={onChange} label={file} />
                </Suspense>
              </QueryState>
            ) : (
              <p className="p-3 text-[13px] text-muted">No files to edit.</p>
            )}
          </div>
          {file === "requirements.txt" && e.env.dropped.length > 0 && (
            <div data-testid="dropped-reqs">
              <Callout tone="warn">
                <span>
                  Not used:{" "}
                  {e.env.dropped.map((d) => (
                    <code key={d} className="mr-1">
                      {d}
                    </code>
                  ))}
                  . Only plain package lines are installed; index, URL and path lines are dropped.
                </span>
              </Callout>
            </div>
          )}
          <span className="text-[12px] text-muted" data-testid="save-state">
            {saved === "saving" ? "Saving…" : saved === "error" ? "Couldn't save: see the message below." : "Saved as you type."} Files the run writes to <code>outputs/</code> come back under{" "}
            <code>runs/&lt;run&gt;/outputs/</code>.
          </span>
          <ErrorText error={write.error} />
        </div>
      </div>
    </Card>
  );
}

function RunCard({ e, cont, onCont }: { e: Experiment; cont: ContinueFrom | null; onCont: (c: ContinueFrom | null) => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const rs = useRunners();
  const [cmd, setCmd] = useState(e.command);
  useEffect(() => setCmd(e.command), [e.command]);
  const update = useMutation({ mutationFn: (b: Parameters<typeof journal.update>[1]) => journal.update(e.id, b), onSuccess: () => void qc.invalidateQueries({ queryKey: ["journal"] }) });
  const usable = usableRunners(rs.data?.runners);
  const chosen = usable.find((r) => r.id === e.runner_id) ?? usable.find((r) => r.is_default) ?? usable.find((r) => r.kind === "local");
  const local = !chosen || chosen.kind === "local";
  const paid = chosen && isPaid(chosen.kind) ? chosen.kind : null;
  const [confirming, setConfirming] = useState(false);
  const envReady = e.env.state?.status === "ready";
  const live = e.live_run;
  const [log, setLog] = useLiveLog({ run_id: live });
  const run = useMutation({
    mutationFn: async (confirm?: PaidConfirm) => {
      if (cmd !== e.command) await journal.update(e.id, { command: cmd });
      return journal.run(e.id, confirm, cont);
    },
    onSuccess: (_r, confirm) => {
      setLog([]);
      setConfirming(false);
      onCont(null);
      void qc.invalidateQueries({ queryKey: ["journal"] });
      toast(confirm && paid ? `Starting on ${PROVIDER_NAME[paid]} (at most ${money(confirm.total)})` : `Running on ${chosen ? runnerLabel(chosen) : "Local"}`);
    },
  });
  const hint = local
    ? "This Mac: free. The environment comes from requirements.txt."
    : paid
      ? "You confirm the most it can cost before each run. Keeps running if you close PaperPath."
      : "Over SSH; keeps running if you close PaperPath. The host installs the environment itself.";
  const stop = useMutation({ mutationFn: () => impl.stop(live ?? "") });
  return (
    <Card className="min-w-0" data-testid="run-card">
      <h2>Run</h2>
      <Field label="Command" htmlFor="exp-cmd">
        <input id="exp-cmd" value={cmd} onChange={(x) => setCmd(x.target.value)} onBlur={() => cmd !== e.command && update.mutate({ command: cmd })} className="font-mono !text-[13px]" maxLength={500} />
      </Field>
      <Field
        label="Run on"
        htmlFor="exp-runner"
        hint={hint}
      >
        <select id="exp-runner" value={chosen?.id ?? "local"} onChange={(x) => update.mutate({ runner_id: x.target.value })} data-testid="exp-runner">
          {usable.map((r) => (
            <option key={r.id} value={r.id}>
              {r.kind === "ssh" ? `${runnerLabel(r)} (SSH)` : runnerLabel(r)}
            </option>
          ))}
        </select>
      </Field>
      {paid && <MachineField e={e} provider={paid} />}
      <Field label="Time limit" htmlFor="exp-limit">
        <select id="exp-limit" value={e.timeout_s} onChange={(x) => update.mutate({ timeout_s: Number(x.target.value) })}>
          {TIME_LIMITS.map((s) => (
            <option key={s} value={s}>
              {limitLabel(s)}
            </option>
          ))}
        </select>
      </Field>
      {cont && (
        <Callout tone="info" title={`Continues from ${cont.name} v${cont.version}`}>
          <span className="flex flex-col gap-1.5" data-testid="exp-continue">
            The next run attaches it read-write and sets <code>PP_RESUME_FROM</code> to its newest complete checkpoint.
            <Button size="sm" variant="ghost" className="self-start" onClick={() => onCont(null)}>
              Don't continue
            </Button>
          </span>
        </Callout>
      )}
      <span className="text-[12px] text-muted">Each run keeps a copy of the code and command under runs/&lt;run&gt;/code/; outputs come back up to 200 MB.</span>
      {local && !envReady && e.env.state ? (
        <EnvConfirm env={e.env.state} levelTitle={e.title} noun="experiment" />
      ) : live ? (
        <Button variant="danger" onClick={() => stop.mutate()} disabled={stop.isPending} data-testid="exp-stop">
          {stop.isPending ? "Stopping…" : "Stop"}
        </Button>
      ) : (
        <Button variant="primary" onClick={() => (paid ? setConfirming(true) : run.mutate(undefined))} disabled={run.isPending || !cmd.trim()} data-testid="exp-run">
          {run.isPending ? "Starting…" : paid ? "Run… (see cost)" : "Run"}
        </Button>
      )}
      {confirming && paid && (
        <PaidConfirmDrawer
          owner={{ kind: "experiment", id: e.id }}
          provider={paid}
          title={`Run on ${PROVIDER_NAME[paid]}`}
          busy={run.isPending}
          continueFrom={cont}
          onClose={() => setConfirming(false)}
          onConfirm={(c) => run.mutate(c)}
        />
      )}
      {live && (
        <pre className="console !min-h-[80px] max-h-[220px] overflow-auto text-[12px]" data-testid="exp-console" aria-live="off">
          {log.length ? log.join("\n") : "Starting…"}
        </pre>
      )}
      <ErrorText error={run.error ?? update.error ?? stop.error} />
    </Card>
  );
}

/** The Run card's Machine line (docs/phases/M9a.md §9.10.2): this provider's machine, or Compute's defaults,
 * and Change, which opens the same picker. A run keeps the machine it started with, so Change waits while one
 * is going. */
function MachineField({ e, provider }: { e: Experiment; provider: Provider }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const saved = e.machines?.[provider] ?? null;
  const q = useMachineQuote(provider, saved);
  const [draft, setDraft] = useState<Machine | null>(null);
  const save = useMutation({
    mutationFn: (m: Machine | null) => journal.setMachine(e.id, provider, m),
    onSuccess: (_r, m) => {
      void qc.invalidateQueries({ queryKey: ["journal"] });
      setDraft(null);
      toast(m ? "Machine saved for this experiment" : "Back to your Compute defaults");
    },
  });
  const live = !!e.live_run;
  const d = q.data;
  return (
    <Field
      label="Machine"
      hint={
        live
          ? "A run is going. Change applies from the next run."
          : d
            ? `${provider === "modal" ? "Up to " : ""}${money(d.price_per_hr)}/hr. Saved with this experiment and used for its next runs.`
            : undefined
      }
    >
      <div className="flex min-h-[var(--h-control)] items-center gap-2 rounded-[var(--radius-control)] border border-line px-2.5 text-[13px]" data-testid="exp-machine">
        <span className="min-w-0 flex-1">{d ? machineSummary(provider, d.machine, d.machine_name) : q.error ? "Can't price it right now" : "…"}</span>
        {!saved && <Pill>your Compute defaults</Pill>}
        <Button size="sm" onClick={() => setDraft(saved ?? d?.machine ?? null)} disabled={live || !d} title={live ? "A run is going: changes apply from the next run" : undefined} data-testid="exp-machine-change">
          Change
        </Button>
      </div>
      {draft && (
        <Drawer
          open
          onOpenChange={(v) => !v && setDraft(null)}
          title="Machine for this experiment"
          description={`${PROVIDER_NAME[provider]} · used for this experiment's next runs`}
          footer={
            <Toolbar>
              <Button variant="primary" onClick={() => save.mutate(draft)} disabled={save.isPending} data-testid="exp-machine-save">
                Save
              </Button>
              <Button variant="ghost" onClick={() => save.mutate(null)} disabled={save.isPending || !saved}>
                Use Compute defaults
              </Button>
            </Toolbar>
          }
        >
          <MachinePicker provider={provider} value={draft} onChange={setDraft} idPrefix="em" />
          <ErrorText error={save.error} />
        </Drawer>
      )}
    </Field>
  );
}

function Runs({ e, onRecord, onContinue }: { e: Experiment; onRecord?: (runId: string) => void; onContinue: (c: ContinueFrom) => void }) {
  return (
    <Card className="min-w-0 gap-2" data-testid="experiment-runs">
      <h2>Runs</h2>
      {e.runs.length ? (
        <ul className="m-0 flex list-none flex-col p-0">
          {e.runs.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-line py-1.5 text-[13px] last:border-b-0">
              <span className="min-w-0">
                {r.runner_kind ? runnerLabel({ kind: r.runner_kind as RunnerKind, name: r.runner ?? "" }) : r.runner}
                <span className="text-muted"> · {new Date(r.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</span>
              </span>
              <span className="flex items-center gap-1.5">
                <Pill tone={RUN_TONE[r.status] ?? "neutral"}>{LIVE.includes(r.status) ? r.status : (RUN_LABEL[r.status] ?? r.status)}</Pill>
                <span className="tabular-nums text-muted">{r.seconds != null ? duration(r.seconds) : ""}</span>
                {r.cost ? <span className="tabular-nums text-muted">{money(r.cost)}</span> : null}
                {onRecord && !LIVE.includes(r.status) && (
                  <Button size="sm" variant="ghost" onClick={() => onRecord(r.id)} data-testid="run-record">
                    Record finding…
                  </Button>
                )}
              </span>
              <MetricList metrics={r.metrics} className="basis-full" />
              {r.metrics_error && <span className="basis-full text-[12px] text-muted">metrics.json wasn't read: {r.metrics_error}</span>}
              {(r.volumes?.length || !LIVE.includes(r.status)) && <RunVolumes run={r} live={LIVE.includes(r.status)} onContinue={e.live_run ? undefined : onContinue} />}
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-[13px] text-muted">No runs yet.</p>
      )}
    </Card>
  );
}
