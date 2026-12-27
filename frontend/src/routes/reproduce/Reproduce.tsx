/**
 * Guided reproduction: the Reproduce goal's guided path (docs/phases/M16.md §16.1.7, M5's engine). Optional,
 * never a step. Spec · editor · Tests / Console / TensorBoard / Hints. Levels are written on demand and
 * validated before you see them.
 */
import { Link, useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Database, Lock, Play, RotateCcw, Square } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Markdown } from "../../components/ai/markdown";
import { DatasetPicker } from "../../components/impl/DatasetPicker";
import { EnvConfirm } from "../../components/impl/EnvConfirm";
import { PaidConfirmDrawer, RemoteStatus, RunnerPicker } from "../../components/impl/RunnerPicker";
import { isPaid, PROVIDER_NAME } from "../../lib/runners";
import { PaperSteps } from "../../components/path/PaperSteps";
import { BusyPill, Pill } from "../../components/ui/pill";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, Label } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { QueryState } from "../../components/ui/state";
import { useToast } from "../../components/toast";
import { ApiError } from "../../lib/api";
import {
  impl,
  pickFile,
  STATUS_TEXT,
  summariseRun,
  useImplNode,
  useLevel,
  useLiveLog,
  type ImplFile,
  type ImplNode,
  type Level,
  type Run,
  type PaidConfirm,
  type TestResult,
} from "../../lib/impl";
import { cn } from "../../lib/utils";

const CodeEditor = lazy(() => import("../../components/impl/CodeEditor"));

type SideTab = "tests" | "console" | "tb" | "hints";

export function ReproducePage() {
  const { pathId, nodeId } = useParams({ from: "/paths/$pathId/papers/$nodeId/reproduce" });
  const search = useSearch({ from: "/paths/$pathId/papers/$nodeId/reproduce" });
  const navigate = useNavigate();
  const q = useImplNode(nodeId);
  const node = q.data;
  const current = node ? (node.levels.find((l) => l.level === search.level) ?? node.levels.find((l) => l.applies)) : undefined;
  const setLevel = (level: number) => void navigate({ to: "/paths/$pathId/papers/$nodeId/reproduce", params: { pathId, nodeId }, search: { level }, replace: true });

  return (
    <div className="impl-shell" data-testid="reproduce-page">
      <QueryState pending={q.isPending} error={q.error}>
        {node && (
          <>
            <Header node={node} pathId={pathId} level={current?.level ?? 1} onLevel={setLevel} />
            {node.implementability === "none" ? (
              <div className="wrap max-w-[720px]">
                <Card dashed className="items-start gap-2" data-testid="impl-none">
                  <p className="text-muted">This paper has nothing to implement on its own: the path builder marked it as having no standalone method to build.</p>
                  <Link to="/paths/$pathId" params={{ pathId }} className="text-accent underline">
                    Change that on the path page
                  </Link>
                </Card>
              </div>
            ) : current?.state ? (
              <LevelView key={current.state.id} levelId={current.state.id} />
            ) : current ? (
              <OpenLevel node={node} level={current.level} canOpen={current.can_open} />
            ) : null}
          </>
        )}
      </QueryState>
    </div>
  );
}

function Header({ node, pathId, level, onLevel }: { node: ImplNode; pathId: string; level: number; onLevel: (n: number) => void }) {
  return (
    <div className="ibar">
      <Link to="/read/$paperId/passes" params={{ paperId: String(node.paper_id) }} search={{ path: pathId }} hash="reproduce" className="crumb text-xs" title="Back to this paper's Reproduce goal" data-testid="back-to-goal">
        ← Reproduce goal
      </Link>
      <span className="text-xs font-semibold text-muted" data-testid="guided-label">
        Guided reproduction · optional
      </span>
      <b className="ibar-title" title={node.title}>
        {node.title}
      </b>
      <PaperSteps
        pathId={pathId}
        nodeId={node.node_id}
        paperId={node.paper_id}
        at="reproduce"
        quizDone={["done", "needs_review"].includes(node.node_status)}
        readDone={!["locked", "available"].includes(node.node_status)}
      />
      {node.implementability !== "none" && (
        <div className="levels" role="tablist" aria-label="Levels">
          {node.levels
            .filter((l) => l.applies)
            .map((l) => (
              <button
                key={l.level}
                role="tab"
                aria-selected={l.level === level}
                className={cn("lvl", l.level === level && "on", l.state?.passed && "done")}
                disabled={!l.can_open && !l.state}
                title={!l.can_open && !l.state ? `Open level ${l.level - 1} first` : undefined}
                onClick={() => onLevel(l.level)}
                data-testid={`lvl-${l.level}`}
              >
                {l.state?.passed ? "✓" : `L${l.level}`} {l.name}
                {l.state?.assisted && <span className="text-[11px] text-muted"> · assisted</span>}
              </button>
            ))}
        </div>
      )}
    </div>
  );
}

function OpenLevel({ node, level, canOpen }: { node: ImplNode; level: number; canOpen: boolean }) {
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => impl.open(node.node_id, level),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["impl", "node", node.node_id] }),
  });
  const what = {
    1: "the paper's core operations as small functions, each a TODO with tests on small, hand-checked cases (CPU, seconds)",
    2: "the level-1 pieces put together into the paper's model or algorithm on dummy inputs (CPU, minutes)",
    3: "a short training run on a subset of the paper's dataset, with TensorBoard and a sanity threshold",
  }[level];
  return (
    <div className="wrap max-w-[720px]">
      <Card className="items-start gap-3" data-testid="open-level">
        <Label>Level {level}</Label>
        <p>
          Builds {what}. It's written for this paper when you open it, then checked: the hidden tests must pass on a reference solution and
          fail on the untouched skeleton before you see them. That takes a minute or two.
        </p>
        <p className="text-[13px] text-muted">Implementation is optional: it never locks the next paper. Passing a level earns focus points ({[4, 6, 10][level - 1]}).</p>
        {canOpen ? (
          <Button variant="primary" onClick={() => m.mutate()} disabled={m.isPending} data-testid="open-level-btn">
            {m.isPending ? "Starting…" : `Write level ${level}`}
          </Button>
        ) : (
          <p className="text-muted">Open level {level - 1} first: this level builds on it.</p>
        )}
        <ErrorText error={m.error} />
      </Card>
    </div>
  );
}

function LevelView({ levelId }: { levelId: string }) {
  const q = useLevel(levelId);
  const lv = q.data;
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {lv && (lv.status === "ready" ? <Workspace lv={lv} /> : <NotReady lv={lv} />)}
    </QueryState>
  );
}

function NotReady({ lv }: { lv: Level }) {
  const qc = useQueryClient();
  const retry = useMutation({ mutationFn: () => impl.retry(lv.id), onSuccess: () => qc.invalidateQueries({ queryKey: ["impl"] }) });
  return (
    <div className="wrap max-w-[760px]" data-testid="level-status" data-status={lv.status}>
      {(lv.status === "authoring" || lv.status === "validating") && (
        <Card className="items-start gap-2">
          <BusyPill>{STATUS_TEXT[lv.status]}</BusyPill>
          <p className="text-[13px] text-muted">
            {lv.status === "authoring"
              ? `Draft ${Math.max(1, lv.attempts)} of 3. The model writes a skeleton, hidden tests and a reference solution.`
              : "The tests must pass against the reference solution and fail against the skeleton you'll get."}
            {lv.attempts > 1 && " The previous draft failed this check, so the model got the test output and is fixing it."}
          </p>
        </Card>
      )}
      {lv.status === "failed" && (
        <Callout tone="bad" title="This level couldn't be written">
          <p className="whitespace-pre-wrap">{lv.error?.split("\n\n")[0]}</p>
          <Button size="sm" className="mt-2" onClick={() => retry.mutate()} disabled={retry.isPending} data-testid="retry-level">
            Retry
          </Button>
        </Callout>
      )}
      {lv.status === "needs_env" && lv.env && <EnvConfirm env={lv.env} levelTitle={lv.title} />}
      {lv.status === "needs_data" && (
        <Card className="items-start gap-2" data-testid="needs-data">
          <Label>Level 3 needs data</Label>
          <p>
            This level trains on {lv.dataset?.name ?? "a dataset"}
            {lv.dataset?.reported_in ? ` (the paper reports it in ${lv.dataset.reported_in})` : ""}. Pick a small subset: it's checked against the reference
            solution before you start.
          </p>
          <DatasetPicker lv={lv} inline />
        </Card>
      )}
    </div>
  );
}

// ---- the workspace -----------------------------------------------------------------------------------
function useAutosave(levelId: string) {
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const pending = useRef(new Map<string, string>());
  const flush = async (path: string) => {
    const content = pending.current.get(path);
    if (content === undefined) return;
    pending.current.delete(path);
    setState("saving");
    try {
      await impl.save(levelId, path, content);
      setState(pending.current.size ? "saving" : "saved");
      setError(null);
    } catch (e) {
      setState("error");
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const schedule = (path: string, content: string) => {
    pending.current.set(path, content);
    const t = timers.current.get(path);
    if (t) clearTimeout(t);
    timers.current.set(path, setTimeout(() => void flush(path), 800));
    setState("saving");
  };
  const flushAll = async () => {
    for (const [p, t] of timers.current) {
      clearTimeout(t);
      timers.current.delete(p);
    }
    await Promise.all([...pending.current.keys()].map(flush));
  };
  useEffect(() => {
    const ts = timers.current;
    return () => {
      for (const t of ts.values()) clearTimeout(t);
    };
  }, []);
  return { state, error, schedule, flushAll };
}

function Workspace({ lv }: { lv: Level }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const files: ImplFile[] = useMemo(() => lv.files.map((f) => ({ ...f, content: drafts[f.path] ?? f.content })), [lv.files, drafts]);
  const [file, setFile] = useState<string | null>(() => pickFile(lv.files, null));
  const [side, setSide] = useState<SideTab>("tests");
  const [dataOpen, setDataOpen] = useState(false);
  const save = useAutosave(lv.id);
  const [runId, setRunId] = useState<string | null>(lv.last_run?.id ?? null);
  const [run, setRun] = useState<Run | null>(lv.last_run);
  const [log, setLog] = useLiveLog({ run_id: runId });
  const running = run?.status === "running" || run?.status === "queued" || run?.status === "provisioning";
  const [confirmKind, setConfirmKind] = useState<"tests" | "train" | null>(null);

  useEffect(() => setFile((f) => pickFile(lv.files, f)), [lv.files]);
  // a finished run (from SSE) refreshes the run, its log and the level (points, passed)
  useEffect(() => {
    if (!runId) return;
    let live = true;
    const load = () =>
      impl
        .getRun(runId)
        .then((r) => {
          if (!live) return;
          setRun(r);
          if (r.log && !["running", "queued", "provisioning"].includes(r.status)) setLog(r.log);
        })
        .catch(() => undefined); // the server is restarting: the next tick (or the SSE reconnect) tries again
    void load();
    const t = setInterval(() => void load(), running ? 3000 : 60000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [runId, running, lv.last_run?.id, lv.last_run?.status]);

  const start = useMutation({
    mutationFn: async ({ kind, confirm }: { kind: "tests" | "train"; confirm?: PaidConfirm }) => {
      await save.flushAll();
      return impl.run(lv.id, kind, confirm);
    },
    onSuccess: (r, { kind }) => {
      setConfirmKind(null);
      setLog([]);
      setRunId(r.run_id);
      setRun({ id: r.run_id, workspace_id: lv.workspace_id, level: lv.level, status: "queued", kind, result: null, created_at: "" });
      setSide(kind === "train" ? "console" : "tests");
    },
    onError: (e) => toast(e instanceof Error ? e.message : String(e)),
  });
  const stop = useMutation({ mutationFn: () => impl.stop(runId!) });
  // a paid run (RunPod, Modal) always goes through the cost confirmation first
  const paid = isPaid(lv.runner.kind) ? lv.runner.kind : null;
  const go = (kind: "tests" | "train") => (paid ? setConfirmKind(kind) : start.mutate({ kind }));
  const reset = useMutation({
    mutationFn: (p: string) => impl.reset(lv.id, p),
    onSuccess: (r) => {
      setDrafts((d) => ({ ...d, [r.path]: r.content }));
      void qc.invalidateQueries({ queryKey: ["impl", "level", lv.id] });
      toast(`${r.path} is back to the skeleton`);
    },
  });

  const isTest = file?.startsWith("tests/");
  const isSolution = file?.startsWith("solution/");
  const shown =
    (isTest ? lv.tests.find((t) => t.path === file) : isSolution ? lv.solution?.find((s) => `solution/${s.path}` === file) : files.find((f) => f.path === file)) ??
    null;
  const summary = summariseRun(run);
  const needsSubset = lv.level === 3 && !lv.subset;

  return (
    <>
      <div className="ibar ibar-2">
        <span className="text-[13px] text-muted">
          Level {lv.level} · {lv.name}
          {lv.passed && (
            <Pill tone="good" className="ml-2">
              passed · +{lv.points_awarded}
            </Pill>
          )}
        </span>
        <span className="flex-1" />
        {lv.level === 3 && (
          <Button size="sm" variant="default" onClick={() => setDataOpen(true)} data-testid="dataset-btn">
            <Database size={14} aria-hidden />
            {lv.subset ? `${lv.dataset?.name ?? "Dataset"} · ${lv.subset.n_samples} samples` : "Pick a dataset subset"}
          </Button>
        )}
        <RunnerPicker lv={lv} disabled={running} />
        <RemoteStatus run={run} />
        {save.state !== "idle" && (
          <span className={cn("text-[12px]", save.state === "error" ? "text-bad" : "text-muted")} data-testid="save-state" title={save.error ?? undefined}>
            {save.state === "saving" ? "Saving…" : save.state === "saved" ? "Saved" : "Not saved"}
          </span>
        )}
        {running ? (
          <Button size="sm" variant="danger" onClick={() => stop.mutate()} disabled={!runId || stop.isPending} data-testid="stop-run">
            <Square size={13} aria-hidden /> Stop
          </Button>
        ) : (
          <>
            {lv.level === 3 && (
              <Button size="sm" variant="default" onClick={() => go("train")} disabled={start.isPending || needsSubset} data-testid="train">
                Train
              </Button>
            )}
            <Button size="sm" onClick={() => go("tests")} disabled={start.isPending || needsSubset} data-testid="run-tests">
              <Play size={13} aria-hidden /> Run tests
            </Button>
          </>
        )}
      </div>
      {confirmKind && paid && (
        <PaidConfirmDrawer
          owner={{ kind: "level", id: lv.id }}
          provider={paid}
          title={`${confirmKind === "train" ? "Train" : "Run the tests"} on ${PROVIDER_NAME[paid]}?`}
          busy={start.isPending}
          onClose={() => setConfirmKind(null)}
          onConfirm={(c) => start.mutate({ kind: confirmKind, confirm: c })}
        />
      )}
      <div className="impl">
        <Spec lv={lv} />
        <div className="editor">
          <div className="ftabs" role="tablist" aria-label="Files">
            {files.map((f) => (
              <button key={f.path} role="tab" aria-selected={file === f.path} className={cn(file === f.path && "on")} onClick={() => setFile(f.path)} data-testid="ftab">
                {f.path}
                {!f.level_file && <span className="text-[10.5px] text-muted"> · earlier level</span>}
              </button>
            ))}
            {lv.tests.map((t) => (
              <button key={t.path} role="tab" aria-selected={file === t.path} className={cn(file === t.path && "on")} onClick={() => setFile(t.path)} title="The hidden tests: read-only" data-testid="ftab-test">
                <Lock size={11} aria-hidden className="mr-1 inline" />
                {t.path}
              </button>
            ))}
            {lv.solution?.map((s) => (
              <button key={s.path} role="tab" aria-selected={file === `solution/${s.path}`} className={cn(file === `solution/${s.path}` && "on")} onClick={() => setFile(`solution/${s.path}`)} data-testid="ftab-solution">
                solution/{s.path}
              </button>
            ))}
          </div>
          <div className="code-host">
            {shown && (
              <Suspense fallback={<div className="p-3 text-[13px] text-muted">Loading the editor…</div>}>
                <CodeEditor
                  path={`${lv.workspace_id}/${file}`}
                  value={shown.content}
                  readOnly={Boolean(isTest || isSolution)}
                  label={`${file} editor`}
                  onChange={(v) => {
                    if (isTest || isSolution || !file) return;
                    setDrafts((d) => ({ ...d, [file]: v }));
                    save.schedule(file, v);
                  }}
                />
              </Suspense>
            )}
          </div>
          {file && !isTest && !isSolution && files.find((f) => f.path === file)?.resettable && (
            <div className="editor-foot">
              <span className="text-[12px] text-muted">{isTest ? "Read-only" : "Autosaves as you type"}</span>
              <Button size="sm" variant="ghost" onClick={() => reset.mutate(file)} disabled={reset.isPending} data-testid="reset-file">
                <RotateCcw size={13} aria-hidden /> Reset file
              </Button>
            </div>
          )}
        </div>
        <div className="side">
          <div className="tabs side-tabs" role="tablist" aria-label="Results">
            {(["tests", "console", ...(lv.level === 3 ? (["tb"] as const) : []), "hints"] as SideTab[]).map((t) => (
              <button key={t} role="tab" aria-selected={side === t} className={cn(side === t && "on")} onClick={() => setSide(t)} data-testid={`side-${t}`}>
                {{ tests: "Tests", console: "Console", tb: "TensorBoard", hints: "Hints" }[t]}
              </button>
            ))}
          </div>
          <div className="panel-body">
            {side === "tests" && <TestsPanel lv={lv} run={run} summary={summary} onShowTests={() => setFile(lv.tests[0]?.path ?? null)} onExplained={() => setSide("hints")} />}
            {side === "console" && <Console lines={log.length ? log : run?.log ?? []} running={running} />}
            {side === "tb" && <TensorBoardPanel lv={lv} />}
            {side === "hints" && <HintsPanel lv={lv} onSolution={(p) => setFile(`solution/${p}`)} />}
          </div>
        </div>
      </div>
      {lv.level === 3 && <DatasetPicker lv={lv} open={dataOpen} onOpenChange={setDataOpen} />}
      <span className="sr-only" aria-live="polite">
        {summary && !running ? summary.text : ""}
      </span>
    </>
  );
}

function Spec({ lv }: { lv: Level }) {
  const [checked, setChecked] = useState<Set<number>>(new Set());
  return (
    <div className="spec" data-testid="spec">
      <span className="label">
        Level {lv.level} · {lv.name.toLowerCase()}
      </span>
      <h2>{lv.title}</h2>
      {lv.spec_md && <Markdown className="text-[13.5px]">{lv.spec_md}</Markdown>}
      {lv.checklist.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <b className="text-[13px]">Checklist</b>
          {lv.checklist.map((c, i) => (
            <label key={i} className="flex items-start gap-2 text-[13px]">
              <input type="checkbox" checked={checked.has(i)} onChange={() => setChecked((s) => new Set(s.has(i) ? [...s].filter((x) => x !== i) : [...s, i]))} />
              <span>{c}</span>
            </label>
          ))}
        </div>
      )}
      {lv.from_paper && (
        <div className="from-paper">
          <span className="label">From the paper · p.{lv.from_paper.page}</span>
          <p>“{lv.from_paper.text}”</p>
        </div>
      )}
      {lv.threshold && (
        <p className="text-[13px]">
          <b>Sanity target:</b> {lv.threshold}
        </p>
      )}
      <div className="text-[12px] text-muted">
        Environment: {lv.env?.packages.map((p) => p.req).join(" · ")}
        <br />
        Points: {lv.points}
        {lv.passed ? ` · earned ${lv.points_awarded}` : lv.solution_seen ? " · half (solution shown)" : ""}
        <br />
        Runs {lv.runner.kind === "local" ? "on your machine" : lv.runner.kind === "runpod" ? "on a rented RunPod machine" : lv.runner.kind === "modal" ? "in a Modal sandbox" : `on ${lv.runner.name}`} in a fresh folder with no API
        keys in its environment. It isn't a security sandbox: read code before you run it.
      </div>
    </div>
  );
}

function TestsPanel({
  lv,
  run,
  summary,
  onShowTests,
  onExplained,
}: {
  lv: Level;
  run: Run | null;
  summary: ReturnType<typeof summariseRun>;
  onShowTests: () => void;
  onExplained: () => void;
}) {
  const tests = run?.kind === "tests" ? (run.result?.tests ?? []) : [];
  if (!run || run.kind !== "tests")
    return (
      <p className="text-[13px] text-muted" data-testid="tests-empty">
        Run the tests to check your implementation. You can read them first:{" "}
        <button className="text-accent underline" onClick={onShowTests}>
          open the test file
        </button>
        . They were checked against a reference solution before you saw them.
      </p>
    );
  return (
    <div className="flex flex-col" data-testid="tests-panel">
      {run.status === "provisioning" && <BusyPill>Starting the pod…</BusyPill>}
      {(run.status === "running" || run.status === "queued") && !tests.length && <BusyPill>Running pytest…</BusyPill>}
      {tests.map((t) => (
        <TestRow key={t.id} t={t} lv={lv} onExplained={onExplained} />
      ))}
      {summary && !["running", "queued", "provisioning"].includes(run.status) && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-[12.5px]">
          <span data-testid="run-summary" data-tone={summary.tone}>
            <Pill tone={summary.tone}>{summary.text}</Pill>
          </span>
          {lv.passed && summary.tone === "good" && <span className="text-muted">Level passed{lv.assisted ? " (assisted)" : ""}.</span>}
        </div>
      )}
    </div>
  );
}

function TestRow({ t, lv, onExplained }: { t: TestResult; lv: Level; onExplained: () => void }) {
  const qc = useQueryClient();
  const ex = useMutation({
    mutationFn: () => impl.explain(lv.id, t.id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["impl", "level", lv.id] });
      onExplained();
    },
  });
  const bad = t.outcome === "failed" || t.outcome === "error";
  return (
    <div className="test" data-testid="test-row" data-outcome={t.outcome}>
      <span className={cn("tic", t.outcome === "passed" ? "pass" : bad ? "fail" : "")} aria-label={t.outcome} />
      <div className="min-w-0">
        <div className="font-mono text-[12.5px]">{t.name}</div>
        {t.doc && <div className="text-[12px] text-muted">{t.doc}</div>}
        {bad && (
          <>
            <div className="diff">{t.message || t.detail?.split("\n").slice(-3).join("\n")}</div>
            <Button size="sm" variant="default" className="mt-1.5" onClick={() => ex.mutate()} disabled={ex.isPending} data-testid="explain">
              {ex.isPending ? "Explaining…" : "Explain this failure"}
            </Button>
            <ErrorText error={ex.error} />
          </>
        )}
      </div>
    </div>
  );
}

function Console({ lines, running }: { lines: string[]; running: boolean }) {
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  return (
    <pre ref={ref} className="console" data-testid="console" aria-live="off">
      {lines.length ? lines.join("\n") : running ? "Starting…" : "(no runs yet)"}
    </pre>
  );
}

function TensorBoardPanel({ lv }: { lv: Level }) {
  const [state, setState] = useState<{ url: string | null; has_runs: boolean; running: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void impl.tb(lv.workspace_id).then((s) => live && setState(s));
    return () => {
      live = false;
    };
  }, [lv.workspace_id, lv.last_run?.id]);
  // the heartbeat keeps TensorBoard alive while this tab is open; it's stopped 10 minutes after the last one
  useEffect(() => {
    if (!state?.running) return;
    const t = setInterval(() => void impl.tbBeat(lv.workspace_id), 60000);
    return () => clearInterval(t);
  }, [state?.running, lv.workspace_id]);
  const start = useMutation({
    mutationFn: () => impl.tbStart(lv.workspace_id),
    onSuccess: (s) => setState(s),
    onError: (e) => setError(e instanceof ApiError || e instanceof Error ? e.message : String(e)),
  });
  if (!state) return <BusyPill>Checking…</BusyPill>;
  if (!state.has_runs)
    return (
      <p className="text-[13px] text-muted" data-testid="tb-empty">
        No runs yet. Press <b>Train</b>: the run logs loss and accuracy here.
      </p>
    );
  if (!state.running || !state.url)
    return (
      <div className="flex flex-col items-start gap-2" data-testid="tb-start">
        <p className="text-[13px] text-muted">TensorBoard runs on your machine on its own port and stops after 10 minutes without this tab open.</p>
        <Button size="sm" onClick={() => start.mutate()} disabled={start.isPending} data-testid="tb-start-btn">
          {start.isPending ? "Starting TensorBoard…" : "Open TensorBoard"}
        </Button>
        {error && <p className="text-[13px] text-bad">{error}</p>}
      </div>
    );
  return (
    <div className="flex h-full flex-col gap-2">
      <div className="flex items-center justify-between text-[12px] text-muted">
        <span>TensorBoard · {new URL(state.url).port}</span>
        <a href={state.url} target="_blank" rel="noreferrer noopener" className="text-accent underline">
          Open in a tab
        </a>
      </div>
      <iframe title="TensorBoard" src={state.url} className="tb-frame" sandbox="allow-scripts allow-same-origin" referrerPolicy="no-referrer" data-testid="tb-frame" />
    </div>
  );
}

function HintsPanel({ lv, onSolution }: { lv: Level; onSolution: (path: string) => void }) {
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const hint = useMutation({ mutationFn: () => impl.hint(lv.id), onSuccess: () => qc.invalidateQueries({ queryKey: ["impl", "level", lv.id] }) });
  const sol = useMutation({
    mutationFn: () => impl.solution(lv.id),
    onSuccess: async (r) => {
      await qc.invalidateQueries({ queryKey: ["impl"] });
      setConfirm(false);
      if (r.files[0]) onSolution(r.files[0].path);
    },
  });
  const names = ["conceptual", "points at the line", "partial snippet"];
  return (
    <div className="flex flex-col gap-3" data-testid="hints-panel">
      {lv.hints.length === 0 && (
        <p className="text-[13px] text-muted">
          Hints escalate: a conceptual nudge, then the function or line, then a partial snippet. They don't cost points. Showing the solution
          marks the level as assisted (half points).
        </p>
      )}
      {lv.hints.map((h, i) => (
        <Card tight key={i} className="gap-1.5" data-testid="hint" data-kind={h.kind}>
          <span className="label">{h.kind === "explain" ? `Why ${h.test} fails` : `Hint ${h.n} of 3 · ${names[h.n - 1]}`}</span>
          <Markdown className="text-[13px]">{h.text}</Markdown>
        </Card>
      ))}
      <div className="flex flex-wrap gap-2">
        {lv.hints_left > 0 && (
          <Button size="sm" variant="default" onClick={() => hint.mutate()} disabled={hint.isPending} data-testid="get-hint">
            {hint.isPending ? "Thinking…" : lv.hints.some((h) => h.kind === "hint") ? "Stronger hint" : "Get a hint"}
          </Button>
        )}
        {!lv.solution_seen &&
          (confirm ? (
            <span className="flex flex-wrap items-center gap-2 text-[13px]">
              {lv.passed ? "You've passed: no points change." : "The level then counts as assisted (half points)."}
              <Button size="sm" variant="danger" onClick={() => sol.mutate()} disabled={sol.isPending} data-testid="confirm-solution">
                Show it
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>
                Cancel
              </Button>
            </span>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => setConfirm(true)} data-testid="show-solution">
              Show solution
            </Button>
          ))}
      </div>
      <ErrorText error={hint.error ?? sol.error} />
    </div>
  );
}
