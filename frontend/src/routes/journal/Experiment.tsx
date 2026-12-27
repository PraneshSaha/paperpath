/** An experiment (docs/phases/M9a.md §9.2): its folder's files (opened in the workspace, §9.11), Run (command, runner, time
 * limit) on this Mac or an SSH host, its runs, and its journal. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MilestoneStrip } from "../../components/speed/MilestoneStrip";
import { useFocusOn } from "../../lib/focusBeat";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { DiscussDrawer } from "../../components/discussion/DiscussDrawer";
import { DiscussionList } from "../../components/discussion/DiscussionList";
import { EnvConfirm } from "../../components/impl/EnvConfirm";
import { Composer, EntryItem, RUN_LABEL, RUN_TONE } from "../../components/journal/Entry";
import { ExperimentGraphCard } from "../../components/journal/ExperimentGraph";
import { SourceMarks, sourceLine } from "../../components/journal/FilePane";
import { StartExperimentDrawer } from "../../components/journal/StartExperiment";
import { GitFork } from "lucide-react";
import { FindingDrawer, type FindingTarget } from "../../components/research/FindingForm";
import { MetricList } from "../../components/research/Metrics";
import { QuestionsUnderTest } from "../../components/research/QuestionsUnderTest";
import { PaperSearch } from "../../components/PaperSearch";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { Modal } from "../../components/ui/modal";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { impl, useLiveLog } from "../../lib/impl";
import { duration, EXPERIMENT_STATUSES, journal, limitLabel, TIME_LIMITS, type ContinueFrom, type Experiment, type ExperimentStatus, type PaperBrief } from "../../lib/journal";
import { ExperimentVolumes, RunVolumes } from "../../components/volumes/ExperimentVolumes";
import { workspace } from "../../lib/workspace";
import { shortTitle } from "../../lib/onward";
import { isPaid, machineSummary, money, PROVIDER_NAME, runnerLabel, useRunners, type Machine, type Provider, type RunnerKind } from "../../lib/runners";
import { MachinePicker, useMachineQuote } from "../../components/impl/MachinePicker";
import { Drawer } from "../../components/ui/drawer";
import { PaidConfirmDrawer, usableRunners } from "../../components/impl/RunnerPicker";
import type { PaidConfirm } from "../../lib/impl";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";

const LIVE = ["queued", "provisioning", "running"];

export function ExperimentPage() {
  const { expId } = useParams({ from: "/journal/$expId" });
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["journal", "experiment", expId], queryFn: () => journal.get(expId) });
  useFocusOn({ experiment_id: expId }); // experiment time (M15)
  useSSE((e) => {
    if (e.experiment_id === expId || e.type === "impl.env") void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] });
    if (e.experiment_id === expId) void qc.invalidateQueries({ queryKey: ["journal", "entries", "exp", expId] });
    // a fork anywhere in the family changes this page's graph (M17)
    if (e.type === "journal.changed") void qc.invalidateQueries({ queryKey: ["journal", "experiments"] });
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
      {e.in_graph && <GraphCard e={e} />}
      <MilestoneStrip m={e.milestones} />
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
  const [unlinking, setUnlinking] = useState<PaperBrief | null>(null); // a link with a purpose (M16): ask first
  const [confirm, setConfirm] = useState(false);
  const [discuss, setDiscuss] = useState(false);
  const [forking, setForking] = useState(false);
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
          <Button size="sm" onClick={() => setForking(true)} data-testid="fork-experiment">
            Fork…
          </Button>
          <StartExperimentDrawer open={forking} onClose={() => setForking(false)} forkFrom={forking ? { id: e.id, title: e.title } : undefined} />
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
      <LineageLine e={e} />
      <div className="flex flex-wrap items-center gap-1.5">
        {e.papers.map((p) => (
          <Pill key={p.id} wrap className="max-w-full">
            <Link to="/read/$paperId" params={{ paperId: String(p.id) }} className="hover:underline">
              {shortTitle(p.title)}
            </Link>
            {p.purpose && (
              <span className="text-muted" data-testid="paper-purpose">
                · {p.purpose === "pass4" ? "pass 4" : "Reproduce"}
              </span>
            )}
            <button type="button" aria-label={`Unlink ${p.title}`} className="text-muted hover:text-fg" onClick={() => (p.purpose ? setUnlinking(p) : link.mutate({ id: p.id, on: false }))}>
              ×
            </button>
          </Pill>
        ))}
        {unlinking && (
          <Modal
            open
            onOpenChange={(v) => !v && setUnlinking(null)}
            title={`Unlink ${shortTitle(unlinking.title)}?`}
            description={
              unlinking.purpose === "pass4"
                ? "This experiment is that paper's pass 4 experiment. Unlinked, its code no longer counts toward pass 4."
                : "This experiment counts toward that paper's Reproduce goal. Unlinked, it no longer does."
            }
            testId="unlink-confirm"
            footer={
              <>
                <Button onClick={() => setUnlinking(null)} data-testid="unlink-keep">
                  Keep linked
                </Button>
                <Button variant="danger" onClick={() => (link.mutate({ id: unlinking.id, on: false }), setUnlinking(null))} data-testid="unlink-ok">
                  Unlink
                </Button>
              </>
            }
          />
        )}
        <Button size="sm" variant="ghost" onClick={() => setLinking((v) => !v)}>
          + Link paper
        </Button>
      </div>
      {linking && <PaperSearch onPick={(id) => link.mutate({ id, on: true })} exclude={e.papers.map((p) => p.id)} error={link.error} />}
      <ErrorText error={open.error ?? exp.error ?? remove.error} />
    </header>
  );
}

const files = (n: number) => `${n} file${n === 1 ? "" : "s"}`;

/** "Forked from A · 4 files, B · 2 files" and "Forks: …" (the Path lineage style); none without relatives (M17). */
export function LineageLine({ e }: { e: Experiment }) {
  if (!e.parents.length && !e.children.length) return null;
  const jump = () => {
    const h = document.getElementById("experiment-graph-title");
    h?.scrollIntoView({ behavior: "smooth", block: "start" });
    h?.focus({ preventScroll: true });
  };
  return (
    <div className="flex flex-col gap-0.5 text-[13px] text-muted" data-testid="lineage">
      {e.parents.length > 0 && (
        <span>
          <GitFork size={13} strokeWidth={1.6} className="mr-1 inline align-[-2px]" aria-hidden />
          Forked from{" "}
          {e.parents.map((p, i) => (
            <span key={p.id}>
              {i > 0 && ", "}
              {p.deleted ? (
                <>
                  <s>{p.title}</s> (removed)
                </>
              ) : (
                <Link to="/journal/$expId" params={{ expId: p.id }} className="text-accent hover:underline">
                  {p.title}
                </Link>
              )}{" "}
              · {files(p.files)}
            </span>
          ))}
        </span>
      )}
      <span>
        Forks:{" "}
        {e.children.length
          ? e.children.map((c, i) => (
              <span key={c.id}>
                {i > 0 && ", "}
                <Link to="/journal/$expId" params={{ expId: c.id }} className="text-accent hover:underline">
                  {c.title}
                </Link>
              </span>
            ))
          : "none yet"}
        {e.in_graph && (
          <>
            {" · "}
            <a href="#experiment-graph-title" className="text-accent hover:underline" onClick={(ev) => (ev.preventDefault(), jump())} data-testid="see-graph">
              see the graph ↓
            </a>
          </>
        )}
      </span>
    </div>
  );
}

/** The graph around this experiment: its family or its line (M17 §17.1.9), with a way to Research. */
function GraphCard({ e }: { e: Experiment }) {
  const navigate = useNavigate();
  const all = useQuery({ queryKey: ["journal", "experiments"], queryFn: journal.experiments });
  return (
    <QueryState pending={all.isPending} error={all.error}>
      {all.data && (
        <ExperimentGraphCard
          lineage={all.data.lineage}
          here={e.id}
          id="experiment-graph-title"
          title="Experiment graph"
          onOpen={(id) => void navigate({ to: "/journal/$expId", params: { expId: id } })}
          action={(scope) => (
            <Link to="/research" search={{ view: "journal", graph: e.id, ...(scope === "line" ? { scope: "line" as const } : {}) }} className="text-[12.5px] text-accent hover:underline" data-testid="open-in-research">
              Open in Research ↗
            </Link>
          )}
        />
      )}
    </QueryState>
  );
}

/** The experiment folder's top level; any row opens it full screen in the workspace (M9a §9.11). */
function Files({ e }: { e: Experiment }) {
  const top = useQuery({ queryKey: ["ws-tree", e.id, "", 0], queryFn: () => workspace.tree(e.id, "") });
  return (
    <Card className="min-w-0" data-testid="experiment-files">
      <div className="flex min-w-0 items-start gap-2">
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <h2>Files</h2>
          <span className="block min-w-0 truncate font-mono text-[12px] text-muted" title={e.folder} data-testid="experiment-folder">
            {e.folder.replace(/^.*\/\.paperpath\//, "~/.paperpath/")}/
          </span>
        </div>
        <Button asChild size="sm" variant="primary">
          <Link to="/journal/$expId/files" params={{ expId: e.id }} search={{}} data-testid="open-files">
            Open files
          </Link>
        </Button>
      </div>
      <QueryState pending={top.isPending} error={top.error}>
        <ul aria-label="Files" className="m-0 flex list-none flex-col overflow-hidden rounded-[var(--radius-control)] border border-line p-0">
          {top.data?.entries.map((f) => (
            <li key={f.path} className="border-b border-line last:border-b-0">
              <Link
                to="/journal/$expId/files"
                params={{ expId: e.id }}
                search={{ path: f.path }}
                className={cn("flex min-h-[32px] items-center gap-2 bg-surface px-2.5 font-mono text-[12.5px] text-fg no-underline hover:bg-surface-2", f.read_only && "text-muted")}
                data-testid={f.kind === "notebook" ? "nb-link" : "file-link"}
              >
                <span className="flex min-w-0 flex-1 items-center gap-1.5" title={f.source ? sourceLine(f.source) : undefined}>
                  <span className="truncate">
                    {f.name}
                    {f.kind === "dir" ? "/" : ""}
                  </span>
                  {f.source && <SourceMarks src={f.source} />}
                </span>
                <span className="font-sans text-[11px] text-muted">{f.kind === "notebook" ? "notebook " : f.kind === "dir" ? "folder " : ""}↗</span>
              </Link>
            </li>
          ))}
        </ul>
        {top.data && top.data.more > 0 && <span className="text-[12px] text-muted">and {top.data.more} more in Open files.</span>}
      </QueryState>
      <span className="text-[12px] text-muted">
        Click any file to open it full screen, with every file and attached volume in the side pane. Files the run writes to <code>outputs/</code> come back under <code>runs/&lt;run&gt;/outputs/</code>.
      </span>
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
    <Card className="min-w-0 scroll-mt-4" id="run" data-testid="run-card">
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
