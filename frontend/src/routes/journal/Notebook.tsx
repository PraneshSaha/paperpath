/** A notebook in the experiment workspace (docs/phases/M9b.md §9b.5, M9a.md §9.11): one editor for the cell you're in, the others as
 * highlighted text; Markdown cells rendered by the app's Markdown; outputs as the server made them safe.
 * Edits go to the server as cell operations (by cell id), so a change made in Jupyter isn't overwritten.
 * A kernel runs cells on this Mac (M9b-1b), an SSH host (M9b-2b), a RunPod pod (M9b-2c) or a Modal sandbox
 * (M9b-3; the paid ones confirmed in the paid drawer's session mode); it outlives the page and PaperPath, and is followed again. A remote kernel
 * works on a copy of the folder: Push files / Pull outputs. Packages go into a running kernel with `%pip install` in a cell or the
 * requirements notice's Install (§9b.13): its result shows in the cell (PipResult) or in the notice. */
import { useNavigate } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Code2, Play, Trash2, Type } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type MutableRefObject, type ReactNode } from "react";
import { Markdown } from "../../components/ai/markdown";
import { EnvConfirm } from "../../components/impl/EnvConfirm";
import { PipResult } from "../../components/journal/PipResult";
import { PaidConfirmDrawer, usableRunners } from "../../components/impl/RunnerPicker";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Drawer } from "../../components/ui/drawer";
import { ErrorText } from "../../components/ui/field";
import { QueryState } from "../../components/ui/state";
import type { PaidConfirm } from "../../lib/impl";
import { journal } from "../../lib/journal";
import {
  KERNEL_LIVE,
  moveTarget,
  nbKey,
  newCellId,
  notebooks,
  useNotebook,
  type Cell,
  type CellMark,
  type CellOp,
  type InstallView,
  type KernelOp,
  type KernelView,
  type NotebookView,
  type Output,
  type ReqsDelta,
} from "../../lib/notebooks";
import { money, useRunners, type Runner } from "../../lib/runners";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";

const CodeEditor = lazy(() => import("../../components/impl/CodeEditor"));
const SAVE_MS = 600;
const KPILL: Record<string, string> = {
  none: "No kernel",
  starting: "Starting…",
  idle: "Idle",
  busy: "Busy",
  lost: "Kernel lost",
  unreachable: "Can't reach the kernel",
  failed: "Didn't start",
};
const files = (xs: string[]) => (xs.length > 3 ? `${xs.slice(0, 3).join(", ")} and ${xs.length - 3} more` : xs.join(", "));

function Highlighted({ text }: { text: string }) {
  const [html, setHtml] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void import("../../components/impl/CodeEditor")
      .then((m) => m.colorize(text))
      .then((h) => live && setHtml(h))
      .catch(() => live && setHtml(null));
    return () => {
      live = false;
    };
  }, [text]);
  // Monaco's colorize escapes the text; until it loads, plain text shows
  return html !== null ? <div className="nb-ro" dangerouslySetInnerHTML={{ __html: html }} /> : <div className="nb-ro">{text || " "}</div>;
}

/** What a live install's output needs from its cell: is it running, has the kernel restarted since, Restart. */
interface PipCtx {
  running: boolean;
  restarted: boolean;
  onRestart: () => void;
}

function OutputView({ o, pip }: { o: Output; pip: PipCtx }) {
  switch (o.k) {
    case "pip":
      return <PipResult o={o} running={pip.running} restarted={pip.restarted} onRestart={pip.onRestart} />;
    case "stream":
      return (
        <pre className={cn("nb-out-text", o.name === "stderr" && "nb-stderr")}>
          {o.text}
          {o.cut && <span className="nb-note"> (cut: over 1 MB)</span>}
        </pre>
      );
    case "error":
      return <pre className="nb-out-err">{o.text}</pre>;
    case "image":
      return (
        <div className="nb-out-img">
          <img alt="An image the cell produced" src={`data:${o.mime};base64,${o.b64}`} />
        </div>
      );
    case "html":
      // sandbox="" and the server's CSP: no scripts, no network loads (docs/phases/M9b.md §9b.6)
      return <iframe className="nb-out-html" sandbox="" title="HTML output (scripts off)" srcDoc={o.srcdoc} />;
    case "markdown":
      return (
        <div className="nb-out-md">
          <Markdown>{o.text}</Markdown>
        </div>
      );
    case "text":
      return <pre className="nb-out-text">{o.text}</pre>;
    case "note":
      return <div className="nb-note">{o.text}</div>;
  }
}

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.max(0, Math.floor(s % 60))).padStart(2, "0")}`;
const hhmm = (iso?: string) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");
const limit = (s: number) => (s >= 3600 ? `${Math.round(s / 360) / 10} h` : `${Math.round(s / 60)} min`);
const hm = (s: number) => (s >= 3600 ? `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m` : `${Math.max(0, Math.floor(s / 60))}m`);
const KINDS = new Set(["local", "ssh", "runpod", "modal"]); // where a kernel can run

/** A ticking clock (ms), for what a paid kernel has cost so far and how long it has left. */
function useNow(on: boolean, every = 15000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    const t = window.setInterval(() => setNow(Date.now()), every);
    return () => window.clearInterval(t);
  }, [on, every]);
  return now;
}

/** Seconds left before the idle stop, counting down between server updates. */
function useIdleLeft(k: KernelView | null): number | null {
  const [now, setNow] = useState(() => Date.now());
  const anchor = useRef<{ at: number; left: number } | null>(null);
  const left = k?.status === "idle" && k.idle_in_s != null ? k.idle_in_s : null;
  useEffect(() => {
    anchor.current = left == null ? null : { at: Date.now(), left };
  }, [left]);
  useEffect(() => {
    if (left == null) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [left]);
  if (left == null || !anchor.current) return null;
  return Math.max(0, anchor.current.left - (now - anchor.current.at) / 1000);
}

/** What the workspace asks of the open file: save what's typed (before a switch, a run or a rename), and a
 * notebook's own rename (it waits behind its saves). */
export interface FileHandle {
  settle: () => Promise<unknown>;
  rename?: (name: string) => Promise<string>;
}
export type SaveStatus = "saved" | "saving" | "error";

export function NotebookEditor({
  expId,
  path,
  handle,
  onState,
}: {
  expId: string;
  path: string;
  handle: MutableRefObject<FileHandle | null>;
  /** its save status and whether a kernel is live (the workspace's bar shows both) */
  onState: (s: { status: SaveStatus; live: boolean }) => void;
}) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const exp = useQuery({ queryKey: ["journal", "experiment", expId], queryFn: () => journal.get(expId) });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] }), ["impl.env"]);
  // requirements.txt saved (here, in another tab, or by a live install): the notice shows what changed (§9b.13)
  useSSE(
    (ev) => {
      if ((ev as { experiment_id?: string }).experiment_id !== expId) return;
      void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] });
      void qc.invalidateQueries({ queryKey: nbKey(expId, path) });
    },
    ["journal.changed"],
  );
  const nb = useNotebook(expId, path);
  const [sel, setSel] = useState<string | null>(null);
  const [mdEdit, setMdEdit] = useState<string | null>(null);
  // the cell Shift+Enter moved to: it takes the keyboard, so the next Shift+Enter runs it in turn
  const [focusId, setFocusId] = useState<string | null>(null);
  const [local, setLocal] = useState<Record<string, string>>({}); // sources typed but not yet sent
  const [status, setStatus] = useState<SaveStatus>("saved");
  const [picking, setPicking] = useState<null | { runAll: boolean }>(null);
  const [machine, setMachine] = useState<string | null>(null); // the runner picked in Start kernel
  const rs = useRunners();
  const timers = useRef<Record<string, number>>({});
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const localRef = useRef(local);
  localRef.current = local;

  const cells = nb.data?.cells ?? [];
  const ids = cells.map((c) => c.id);
  const kernel = nb.data?.kernel ?? null;
  const marks = nb.data?.marks ?? {};
  const live = !!kernel && KERNEL_LIVE.has(kernel.status);

  /** Send operations in order (one at a time), then show what the server now has. */
  const send = useCallback(
    (ops: CellOp[]) => {
      if (!ops.length) return chain.current;
      setStatus("saving");
      chain.current = chain.current.then(async () => {
        try {
          const v = await notebooks.apply(expId, path, ops);
          qc.setQueryData<NotebookView>(nbKey(expId, path), v);
          setLocal((m) => {
            const next = { ...m };
            for (const op of ops) if (op.op === "set_source" && next[op.id] === op.source) delete next[op.id];
            return next;
          });
          if (v.external) toast("This notebook was changed outside PaperPath; your edits were merged into it.");
          if (v.refused?.length) toast(v.refused[0].reason);
          setStatus("saved");
        } catch {
          setStatus("error");
        }
      });
      return chain.current;
    },
    [expId, path, qc, toast],
  );

  /** Pending source edits as operations, their timers cleared (sent before a structural change or a run). */
  const flush = useCallback((): CellOp[] => {
    const ops: CellOp[] = [];
    for (const [id, t] of Object.entries(timers.current)) {
      window.clearTimeout(t);
      delete timers.current[id];
      if (localRef.current[id] !== undefined) ops.push({ op: "set_source", id, source: localRef.current[id] });
    }
    return ops;
  }, []);

  const edit = (id: string, v: string) => {
    setLocal((m) => ({ ...m, [id]: v }));
    setStatus("saving");
    window.clearTimeout(timers.current[id]);
    timers.current[id] = window.setTimeout(() => {
      delete timers.current[id];
      void send([{ op: "set_source", id, source: v }]);
    }, SAVE_MS);
  };

  const structural = (op: CellOp) => void send([...flush(), op]);
  const add = (after: string | null, type: "code" | "markdown") => {
    const id = newCellId();
    structural({ op: "insert", after, type, id });
    setSel(id);
    setFocusId(id);
    if (type === "markdown") setMdEdit(id);
  };

  // ---- the kernel ----
  const runCells = async (which?: string[]) => {
    await send(flush()); // the kernel runs what's saved: save first
    try {
      await notebooks.run(expId, path, which);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't run that.");
    }
  };
  const op = useMutation({
    mutationFn: (o: KernelOp) => (o === "restart_run_all" ? send(flush()).then(() => notebooks.kernel(expId, path, o)) : notebooks.kernel(expId, path, o)),
    onSuccess: (_r, o) => {
      if (o === "keepalive") toast("Kept alive: the idle clock restarts");
      if (o === "stop") toast("Kernel stopped");
    },
    onError: (e) => toast(e instanceof Error ? e.message : "That didn't work."),
  });
  const start = useMutation({
    mutationFn: ({ runAll, confirm }: { runAll: boolean; confirm?: PaidConfirm }) =>
      send(flush()).then(() => notebooks.start(expId, path, runAll, chosen?.id ?? "local", confirm)),
    onSuccess: () => {
      setPicking(null);
      void qc.invalidateQueries({ queryKey: nbKey(expId, path) });
    },
  });
  /** requirements.txt changed under a live kernel: stop it, then the usual Start drawer on the same machine
   * (the install step and, for a paid machine, its confirmation are never skipped) */
  const stopAndStart = async () => {
    if (!kernel) return;
    setMachine(kernel.runner_id);
    try {
      await op.mutateAsync("stop");
    } catch {
      return;
    }
    void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] });
    void qc.invalidateQueries({ queryKey: nbKey(expId, path) }); // the bar shows it stopped, not the old kernel
    setPicking({ runAll: false });
  };
  /** the notice's Install into this kernel (§9b.13); pressed while it's still queued, it's withdrawn */
  const [watching, setWatching] = useState(false); // this page pressed Install: show how it ended
  const install = useMutation({
    mutationFn: () => notebooks.install(expId, path),
    onMutate: () => setWatching(true),
    onSuccess: (r) => {
      if (r.withdrawn) {
        setWatching(false);
        toast("Install withdrawn");
      }
      void qc.invalidateQueries({ queryKey: nbKey(expId, path) });
    },
  });
  const push = useMutation({
    mutationFn: () => send(flush()).then(() => notebooks.push(expId, path)),
    onSuccess: (r) => toast(r.files.length ? `Pushed ${r.files.length} changed file${r.files.length === 1 ? "" : "s"} (${files(r.files)})` : "Nothing changed since the last push"),
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't push the files."),
  });
  const pull = useMutation({
    mutationFn: () => notebooks.pull(expId, path),
    onSuccess: (r) => toast(r.files.length ? `Pulled outputs/: ${files(r.files)}` : "outputs/ has nothing new"),
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't pull outputs/."),
  });
  const next = (id: string) => {
    const i = ids.indexOf(id);
    setMdEdit(null);
    const c = cells[i];
    if (c?.type === "code") {
      if (live) void runCells([id]);
      else {
        toast("Start a kernel to run cells");
        setPicking({ runAll: false });
      }
    }
    if (i >= 0 && i < ids.length - 1) {
      setSel(ids[i + 1]);
      setFocusId(ids[i + 1]);
    } else add(id, "code");
  };

  const prev = useRef<string | null>(null);
  useEffect(() => {
    const s = kernel?.status ?? null;
    if (prev.current === "starting" && s === "idle") toast("Kernel ready");
    if (prev.current && KERNEL_LIVE.has(prev.current) && s === "lost") toast("The kernel was lost");
    if (prev.current === "starting" && s === "failed") toast("The kernel didn't start");
    prev.current = s;
  }, [kernel?.status, toast]);

  useEffect(() => {
    if (!sel && ids.length) setSel(ids[0]);
  }, [ids, sel]);
  // leaving this notebook (another file picked in the pane): send what was typed, behind any save in flight
  useEffect(
    () => () => {
      const ops = flush();
      if (ops.length)
        chain.current = chain.current
          .then(() => notebooks.apply(expId, path, ops))
          .then((v) => qc.setQueryData<NotebookView>(nbKey(expId, path), v))
          .catch(() => undefined);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one notebook per mount (the workspace keys it by path)
    [],
  );

  // ---- renaming (docs/phases/M9b.md §9b.11) ----
  const navigate = useNavigate();
  const renamingHere = useRef(false);
  /** Show the notebook under its new name: the view moves to the new key, the URL is replaced. */
  const moveTo = (to: string) => {
    const v = qc.getQueryData<NotebookView>(nbKey(expId, path));
    if (v) qc.setQueryData<NotebookView>(nbKey(expId, to), { ...v, path: to });
    qc.removeQueries({ queryKey: nbKey(expId, path), exact: true });
    void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] });
    void navigate({ to: "/journal/$expId/files", params: { expId }, search: { path: to }, replace: true });
  };
  const rename = async (name: string) => {
    renamingHere.current = true;
    try {
      // what's typed is saved first, and the rename waits its turn behind every save
      const p = send(flush()).then(() => journal.renameFile(expId, path, name));
      chain.current = p.catch(() => undefined);
      const r = await p;
      if (r.path !== path) {
        moveTo(r.path);
        toast(`Renamed to ${r.path}. Its past sessions and journal entries moved with it.`);
      }
      return r.path;
    } finally {
      renamingHere.current = false;
    }
  };
  handle.current = { settle: () => send(flush()), rename };
  // renamed in another tab (or from the Files list): follow it, and send what was typed here to the new name
  useSSE(
    (ev) => {
      const r = ev as { experiment_id?: string; path?: string; to?: string };
      if (r.experiment_id !== expId || r.path !== path || !r.to || renamingHere.current) return;
      const to = r.to;
      const ops = flush();
      moveTo(to);
      if (ops.length)
        chain.current = chain.current
          .then(() => notebooks.apply(expId, to, ops))
          .then((v) => qc.setQueryData<NotebookView>(nbKey(expId, to), v))
          .catch(() => setStatus("error"));
      toast(`This notebook was renamed to ${to}`);
    },
    ["notebook.renamed"],
  );

  const idleLeft = useIdleLeft(kernel);
  useEffect(() => onState({ status, live }), [status, live, onState]);
  const renamable = exp.data?.files.find((f) => f.path === path)?.renamable ?? false;
  const env = exp.data?.nb_env.state ?? null;
  // where a kernel can run: this Mac, SSH hosts, RunPod and Modal (once their key or token is saved)
  const machines = usableRunners(rs.data?.runners).filter((r) => KINDS.has(r.kind));
  const chosen: Runner | undefined = machines.find((r) => r.id === (machine ?? kernel?.runner_id)) ?? machines.find((r) => r.kind === "local");
  const remote = chosen?.kind === "ssh";
  const paid = chosen?.kind === "runpod" || chosen?.kind === "modal";
  const onModal = chosen?.kind === "modal";
  const choice = <MachineChoice machines={machines} chosen={chosen} onPick={setMachine} />;
  return (
    <div className="mx-auto flex w-full max-w-[1040px] flex-col gap-3 px-4 py-3.5 max-[760px]:px-3" data-testid="notebook-page">
      {renamable && live && (
        <span className="text-[12.5px] text-muted" data-testid="nb-rename-locked">
          Can't rename while the kernel is running: stop it first.
        </span>
      )}
      <QueryState pending={nb.isPending} error={nb.error}>
        <KernelBar
          k={kernel}
          busy={op.isPending || start.isPending}
          moving={push.isPending || pull.isPending}
          onPick={(runAll) => setPicking({ runAll })}
          onOp={(o) => op.mutate(o)}
          onRunAll={() => void runCells()}
          onPush={() => push.mutate()}
          onPull={() => pull.mutate()}
        />
        {live && (kernel?.reqs || kernel?.install || install.error) && (
          <ReqsChanged
            reqs={kernel?.reqs ?? null}
            install={kernel?.install ?? null}
            watching={watching}
            error={install.error}
            busy={op.isPending || start.isPending || install.isPending}
            onInstall={() => install.mutate()}
            onStopAndStart={() => void stopAndStart()}
            onDismiss={() => {
              setWatching(false);
              install.reset();
            }}
          />
        )}
        {kernel?.status === "idle" && idleLeft != null && idleLeft < 300 && (
          <div data-testid="nb-idle">
            <Callout tone="info">
              <span className="flex flex-wrap items-center justify-between gap-2.5">
                <span>
                  No cell has run for a while. The {kernel.paid ? "pod" : "kernel"} stops in <b className="tabular-nums">{mmss(idleLeft)}</b> (idle limit {limit(kernel.idle_limit_s)})
                  {kernel.kind === "local" ? "." : " and outputs/ is pulled first."}
                </span>
                <Button size="sm" variant="primary" onClick={() => op.mutate("keepalive")} data-testid="nb-keepalive">
                  Keep alive
                </Button>
              </span>
            </Callout>
          </div>
        )}
        {kernel?.status === "unreachable" && (
          <div data-testid="nb-unreachable">
            <Callout tone="warn">
              <span>
                <b>Can't reach {kernel.runner}</b>
                {kernel.since ? ` since ${hhmm(kernel.since)}` : ""}. The kernel may still be running there; PaperPath keeps trying and picks it up when the host answers.
                {kernel.error ? <span className="block text-[12.5px] text-muted">{kernel.error}</span> : null}
              </span>
            </Callout>
          </div>
        )}
        {kernel?.status === "failed" && (
          <div data-testid="nb-failed">
            <Callout tone="warn">
              <span>
                <b>The kernel didn't start on {kernel.runner}.</b> {kernel.error}
              </span>
            </Callout>
          </div>
        )}
        {kernel?.status === "lost" && (
          <div data-testid="nb-lost">
            <Callout tone="warn">
              <span>
                <b>{kernel.end_reason === "crashed" ? "The kernel stopped unexpectedly." : "The kernel was lost."}</b> It stopped outside PaperPath
                {kernel.ended_at ? ` (${hhmm(kernel.ended_at)})` : ""}. Its variables are gone; the outputs below are from it.
                {kernel.paid && kernel.cost != null ? ` Billing stopped when the pod ended: ${money(kernel.cost)}.` : ""}
              </span>
            </Callout>
          </div>
        )}
        <div className="nb-cells" aria-label="Cells" data-testid="nb-cells">
          {cells.map((c, i) => (
            <CellView
              key={c.id}
              c={c}
              index={i}
              mark={marks[c.id]}
              source={local[c.id] ?? c.source}
              selected={sel === c.id}
              editingMd={mdEdit === c.id}
              focus={focusId === c.id}
              cellPath={`nb/${expId}/${path}/${c.id}`}
              pip={{
                running: marks[c.id] === "running" || marks[c.id] === "queued",
                restarted: !!kernel && live && c.session === kernel.id && kernel.gen > (c.gen ?? 0),
                onRestart: () => op.mutate("restart"),
              }}
              onSelect={() => setSel(c.id)}
              onEdit={(v) => edit(c.id, v)}
              onNext={() => next(c.id)}
              onRun={() => (live ? void runCells([c.id]) : (toast("Start a kernel to run cells"), setPicking({ runAll: false })))}
              onMdEdit={(on) => setMdEdit(on ? c.id : null)}
              onMove={(dir) => {
                const after = moveTarget(ids, c.id, dir);
                if (after !== undefined) structural({ op: "move", id: c.id, after });
              }}
              onDelete={() => {
                structural({ op: "delete", id: c.id });
                setSel(ids[i + 1] ?? ids[i - 1] ?? null);
              }}
              onType={(t) => {
                structural({ op: "set_type", id: c.id, type: t });
                if (t === "markdown") setMdEdit(c.id);
              }}
            />
          ))}
        </div>
        <div className="flex flex-wrap items-center justify-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => add(ids[ids.length - 1] ?? null, "code")} data-testid="nb-add-code">
            + Code
          </Button>
          <Button size="sm" variant="ghost" onClick={() => add(ids[ids.length - 1] ?? null, "markdown")} data-testid="nb-add-md">
            + Markdown
          </Button>
          <span className="basis-full text-center text-[12px] text-muted">Shift+Enter runs a cell · a real .ipynb: it opens in Jupyter too</span>
        </div>
      </QueryState>
      {picking !== null && paid && chosen && (
        <PaidConfirmDrawer
          owner={{ kind: "experiment", id: expId }}
          provider={onModal ? "modal" : "runpod"}
          session
          title={`${path} · notebook session`}
          description={
            onModal
              ? picking.runAll
                ? "Start a new kernel in a Modal sandbox, then run every cell in order"
                : "A Modal sandbox runs this kernel, billed per second, and ends when it stops."
              : picking.runAll
                ? "Start a new kernel on a RunPod pod, then run every cell in order"
                : "A pod is rented for this kernel and terminated when it stops."
          }
          busy={start.isPending}
          onClose={() => setPicking(null)}
          onConfirm={(c) => start.mutate({ runAll: picking.runAll, confirm: c })}
          lead={choice}
        >
          {onModal && (
            <div data-testid="nb-modal-lag">
              <Callout tone="info">
                Output arrives in steps of several seconds on Modal (it comes back through Modal's storage). RunPod, an SSH host or This Mac are better for quick interactive cells.
              </Callout>
            </div>
          )}
          <p className="m-0 text-[13px] text-muted" data-testid="nb-paid-files">
            {onModal
              ? "The experiment folder (minus runs/ and outputs/) is copied to Modal. Push files sends later changes (at most 5 MB at a time); outputs/ comes back when you stop or press Pull outputs."
              : "The experiment folder (minus runs/ and outputs/) is copied to the pod. Push files sends later changes; outputs/ comes back when you stop or press Pull outputs."}
          </p>
          <p className="m-0 text-[13px] text-muted">
            {onModal
              ? "Environment: requirements.txt plus ipykernel (added for notebooks), built into an image Modal keeps (the first build takes a minute or two). It's a separate image from your runs'."
              : "Environment: requirements.txt plus ipykernel (added for notebooks), installed on the pod as it starts (about a minute, billed). It's a separate env from your runs'."}
          </p>
          <ErrorText error={start.error} />
        </PaidConfirmDrawer>
      )}
      <Drawer
        open={picking !== null && !paid}
        onOpenChange={(o) => !o && setPicking(null)}
        title={`${path} · notebook session`}
        description={picking?.runAll ? "Start a new kernel, then run every cell in order" : "Start a kernel"}
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-2">
            <ErrorText error={start.error} />
            <Button variant="ghost" onClick={() => setPicking(null)}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => start.mutate({ runAll: !!picking?.runAll })} disabled={start.isPending || (!remote && env?.status !== "ready")} data-testid="nb-start">
              {start.isPending ? "Starting…" : picking?.runAll ? "Start and run all" : "Start kernel"}
            </Button>
          </div>
        }
      >
        <div className="flex flex-col gap-3" data-testid="nb-start-drawer">
          {choice}
          <Callout tone="info">
            {remote
              ? `Free (your machine). The folder (minus runs/ and outputs/) is copied there; Push files sends later changes, and outputs/ comes back when you stop or press Pull outputs. Stops after ${limit(kernel?.idle_limit_s ?? 7200)} idle, 12 h at most.`
              : `Runs in the experiment folder itself: what the notebook writes lands there. Stops after ${limit(kernel?.idle_limit_s ?? 7200)} idle.`}
          </Callout>
          {remote ? (
            <p className="m-0 text-[13px] text-muted">
              Environment: requirements.txt plus ipykernel (added for notebooks), installed on {chosen?.name} the first time (about a minute). It's a separate env from your runs', so runs aren't affected.
            </p>
          ) : (
            env && env.status !== "ready" && <EnvConfirm env={env} levelTitle={path} noun="notebook" />
          )}
        </div>
      </Drawer>
    </div>
  );
}

const names = (xs: string[]) => xs.join(", ");
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** requirements.txt and the live kernel (§9b.13): new packages can be installed into it (or it's stopped and started); a removed,
 * changed or not-installable line needs a fresh kernel; while an install runs, its progress; once one this page started ends, how
 * it went (installed, with Dismiss; or why not, with Try again). */
export function ReqsChanged({
  reqs,
  install,
  watching,
  error,
  busy,
  onInstall,
  onStopAndStart,
  onDismiss,
}: {
  reqs: ReqsDelta | null;
  install: InstallView | null;
  /** this page pressed Install: its end is shown until dismissed */
  watching: boolean;
  /** the install call failed (can't reach the kernel, …) */
  error: unknown;
  busy: boolean;
  onInstall: () => void;
  onStopAndStart: () => void;
  onDismiss: () => void;
}) {
  const stopStart = (primary: boolean) => (
    <Button size="sm" variant={primary ? "primary" : "default"} onClick={onStopAndStart} disabled={busy} data-testid="nb-stop-start">
      Stop and start
    </Button>
  );
  const row = (tone: "info" | "good" | "warn" | "bad", state: string, text: ReactNode, acts: ReactNode) => (
    <div data-testid="nb-reqs-changed" data-state={state}>
      <Callout tone={tone}>
        <span className="nb-reqs flex flex-wrap items-center justify-between gap-2.5">
          <span className="min-w-0">{text}</span>
          {acts && <span className="flex flex-wrap gap-1.5">{acts}</span>}
        </span>
      </Callout>
    </div>
  );
  if (install && install.state !== "done") {
    const waiting = install.state === "waiting";
    return row(
      "info",
      waiting ? "waiting" : "installing",
      <>
        <span className="spin mr-1.5 align-[-1px]" aria-hidden="true" />
        {waiting ? `Waiting for the running cell, then installing ${names(install.pkgs)} into this kernel…` : `Installing ${names(install.pkgs)} into this kernel…`}
        {!waiting && install.line && <span className="block truncate font-mono text-[12px] text-muted">{install.line}</span>}
      </>,
      waiting ? (
        <Button size="sm" onClick={onInstall} disabled={busy} data-testid="nb-install">
          Cancel install
        </Button>
      ) : (
        <Button size="sm" disabled data-testid="nb-install">
          Install into this kernel
        </Button>
      ),
    );
  }
  if (watching && install?.state === "done" && install.result) {
    const items = install.result.items;
    const bad = items.filter((it) => it.status === "failed" || it.status === "refused" || it.status === "stop_start");
    if (!bad.length) {
      return row(
        "good",
        "installed",
        <>✓ {names(items.map((it) => it.name || it.req))} {items.length === 1 ? "is" : "are"} installed in this kernel.</>,
        <Button size="sm" variant="ghost" aria-label="Dismiss" onClick={onDismiss} data-testid="nb-reqs-dismiss">
          ✕
        </Button>,
      );
    }
    return row(
      "bad",
      "failed",
      <>{bad[0].status === "stop_start" ? `${bad[0].name} was installed, but it can't load in this kernel: Stop and start to use it.` : bad[0].message || "Nothing was installed."}</>,
      <>
        {!!reqs?.installable.length && (
          <Button size="sm" onClick={onInstall} disabled={busy} data-testid="nb-install">
            Try again
          </Button>
        )}
        {stopStart(false)}
      </>,
    );
  }
  if (error) {
    return row(
      "bad",
      "error",
      <>{error instanceof Error ? error.message : "Couldn't install into this kernel."}</>,
      <>
        {!!reqs?.installable.length && (
          <Button size="sm" onClick={onInstall} disabled={busy} data-testid="nb-install">
            Try again
          </Button>
        )}
        {stopStart(false)}
      </>,
    );
  }
  if (!reqs) return null;
  const stuck = reqs.add.filter((x) => !reqs.installable.includes(x));
  const fresh = [
    reqs.remove.length ? <>no longer lists <b>{names(reqs.remove)}</b></> : null,
    reqs.change.length ? <>changes <b>{names(reqs.change)}</b></> : null,
    stuck.length ? <>has <b>{names(stuck)}</b>, which can't go into a running kernel</> : null,
  ].filter(Boolean);
  const can = reqs.installable.length > 0;
  const installBtn = can && (
    <Button size="sm" variant="primary" onClick={onInstall} disabled={busy} data-testid="nb-install">
      Install into this kernel
    </Button>
  );
  if (!fresh.length) {
    return row(
      "info",
      "new",
      <>
        <code>requirements.txt</code> has {plural(reqs.installable.length, "new package", "new packages")}: <b>{names(reqs.installable)}</b>.
      </>,
      <>
        {installBtn}
        {stopStart(false)}
      </>,
    );
  }
  const why = reqs.remove.length ? "Removing a package needs a fresh kernel." : reqs.change.length ? "Changing a package needs a fresh kernel." : "Stop and start to install it.";
  return row(
    "warn",
    "fresh",
    <>
      <code>requirements.txt</code>{" "}
      {fresh.map((f, i) => (
        <span key={i}>
          {i ? "; " : ""}
          {f}
        </span>
      ))}
      . {why}
      {can && (
        <>
          {" "}
          The new {plural(reqs.installable.length, "package", "packages")} (<b>{names(reqs.installable)}</b>) can go in now.
        </>
      )}
    </>,
    <>
      {installBtn}
      {stopStart(!can)}
    </>,
  );
}

function KernelBar({
  k,
  busy,
  moving,
  onPick,
  onOp,
  onRunAll,
  onPush,
  onPull,
}: {
  k: KernelView | null;
  busy: boolean;
  moving: boolean;
  onPick: (runAll: boolean) => void;
  onOp: (o: KernelOp) => void;
  onRunAll: () => void;
  onPush: () => void;
  onPull: () => void;
}) {
  const s = k?.status ?? "none";
  const live = KERNEL_LIVE.has(s);
  const gone = s === "unreachable"; // nothing reaches it but Stop (which says if it can't)
  return (
    <div className="nbbar" role="toolbar" aria-label="Kernel" data-testid="nb-kernelbar">
      <span className={cn("kpill", s)} data-testid="kernel" data-status={s}>
        <i aria-hidden="true" />
        {KPILL[s]}
      </span>
      {k && <MachineLine k={k} />}
      <span className="flex-1" />
      {!live && (
        <Button size="sm" variant={s === "lost" ? "default" : "primary"} onClick={() => onPick(false)} data-testid="nb-pick">
          {s === "lost" ? "Start a new kernel…" : "Start kernel…"}
        </Button>
      )}
      {s === "lost" && (
        <Button size="sm" variant="primary" onClick={() => onPick(true)} data-testid="nb-rerun">
          Restart and run all
        </Button>
      )}
      {live && (
        <>
          <Button size="sm" variant="default" onClick={onRunAll} disabled={s !== "idle" || busy} data-testid="nb-runall">
            Run all
          </Button>
          <Button size="sm" variant="default" onClick={() => onOp("interrupt")} disabled={s !== "busy"} data-testid="nb-interrupt">
            Interrupt
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onOp("restart")} disabled={busy || s === "starting" || gone} data-testid="nb-restart">
            Restart
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onOp("restart_run_all")} disabled={busy || s === "starting" || gone} data-testid="nb-rerun">
            Restart and run all
          </Button>
          {k?.kind !== "local" && (
            <>
              <Button size="sm" variant="ghost" onClick={onPush} disabled={moving || s === "starting" || gone} title="Send the files you changed since the kernel started" data-testid="nb-push">
                Push files
              </Button>
              <Button size="sm" variant="ghost" onClick={onPull} disabled={moving || s === "starting" || gone} title="Bring outputs/ back" data-testid="nb-pull">
                Pull outputs
              </Button>
            </>
          )}
          <Button size="sm" variant="ghost" onClick={() => onOp("stop")} disabled={busy} data-testid="nb-stop">
            Stop
          </Button>
        </>
      )}
    </div>
  );
}

/** Where the kernel runs, and for a paid one what it costs: "RunPod · RTX A4000 · $0.29 so far · 3h 20m left ·
 * stops after 30 min idle" (counted here from the rate, between server updates). */
function MachineLine({ k }: { k: KernelView }) {
  const live = KERNEL_LIVE.has(k.status);
  const now = useNow(live && !!k.paid);
  const step = k.status === "starting" && k.step ? ` · ${k.step}` : "";
  if (!k.paid) return <span className="costline" data-testid="nb-machine">{`${k.runner} · free${step}`}</span>;
  const since = k.billing_since ? Date.parse(k.billing_since) : null;
  const cost = k.price_per_hr && since ? (k.price_per_hr * Math.max(0, now - since)) / 3.6e6 : null;
  const left = k.deadline_at ? (Date.parse(k.deadline_at) - now) / 1000 : null;
  return (
    <span className="costline" data-testid="nb-machine">
      {k.runner}
      {k.machine ? ` · ${k.machine}` : ""}
      {live && cost != null && (
        <>
          {" · "}
          <b data-testid="nb-cost">{money(cost)}</b> so far
        </>
      )}
      {live && left != null && left > 0 && k.status !== "starting" ? ` · ${hm(left)} left` : ""}
      {live && k.status !== "starting" ? ` · stops after ${limit(k.idle_limit_s)} idle` : ""}
      {step}
    </span>
  );
}

/** "Where it runs": this Mac, SSH hosts, RunPod, Modal (paid: the drawer becomes the cost confirmation). */
function MachineChoice({ machines, chosen, onPick }: { machines: Runner[]; chosen: Runner | undefined; onPick: (id: string) => void }) {
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="mb-1 text-[12px] font-semibold tracking-wide text-muted uppercase">Where it runs</legend>
      <div className="runnerseg" role="group" aria-label="Machine" data-testid="nb-machines">
        {machines.map((r) => (
          <button key={r.id} type="button" aria-pressed={r.id === chosen?.id} onClick={() => onPick(r.id)} data-testid={`nb-machine-${r.kind}`}>
            <b>{r.kind === "local" ? "This Mac" : r.kind === "ssh" ? `${r.name} (SSH)` : r.name}</b>
            <small>{r.kind === "local" ? "free · runs in the experiment folder" : r.kind === "ssh" ? "free · your machine" : r.kind === "modal" ? "paid · output every few seconds" : "paid · billed per second"}</small>
          </button>
        ))}
      </div>
      <span className="text-[12px] text-muted">The kernel keeps running if you close PaperPath or the laptop sleeps; it's picked up again when you're back.</span>
    </fieldset>
  );
}

const MARK_NOTE: Partial<Record<CellMark, string>> = {
  queued: "Queued: runs after the cell above.",
  aborted: "Not run: the batch stopped at an earlier error or interrupt.",
};

function CellView({
  c,
  index,
  mark,
  source,
  selected,
  editingMd,
  focus,
  cellPath,
  pip,
  onSelect,
  onEdit,
  onNext,
  onRun,
  onMdEdit,
  onMove,
  onDelete,
  onType,
}: {
  c: Cell;
  index: number;
  mark?: CellMark;
  source: string;
  selected: boolean;
  editingMd: boolean;
  /** Shift+Enter landed here: take the keyboard */
  focus: boolean;
  cellPath: string;
  pip: PipCtx;
  onSelect: () => void;
  onEdit: (v: string) => void;
  onNext: () => void;
  onRun: () => void;
  onMdEdit: (on: boolean) => void;
  onMove: (dir: -1 | 1) => void;
  onDelete: () => void;
  onType: (t: "code" | "markdown") => void;
}) {
  const isMd = c.type === "markdown";
  const mdRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focus && isMd && !editingMd) mdRef.current?.focus();
  }, [focus, isMd, editingMd]);
  const tools = (
    <div className="nb-tools" role="toolbar" aria-label={`Cell ${index + 1}`}>
      {!isMd && (
        <button type="button" aria-label="Run cell" title="Run (Shift+Enter)" onClick={onRun}>
          <Play size={13} />
        </button>
      )}
      <button type="button" aria-label="Move up" onClick={() => onMove(-1)}>
        <ArrowUp size={13} />
      </button>
      <button type="button" aria-label="Move down" onClick={() => onMove(1)}>
        <ArrowDown size={13} />
      </button>
      <button type="button" aria-label={isMd ? "Make it a code cell" : "Make it a Markdown cell"} onClick={() => onType(isMd ? "code" : "markdown")}>
        {isMd ? <Code2 size={13} /> : <Type size={13} />}
      </button>
      <button type="button" aria-label="Delete cell" onClick={onDelete}>
        <Trash2 size={13} />
      </button>
    </div>
  );
  const gut = isMd ? "" : mark === "running" ? "[*]" : mark === "queued" ? "[ ]" : `[${c.execution_count ?? " "}]`;
  return (
    <div
      className={cn("nb-cell", selected && "sel", mark === "stale" && "stale")}
      data-cell={c.id}
      data-type={c.type}
      data-mark={mark ?? ""}
      // a click on the cell's margin (not its editor) gives the cell itself the keyboard, as in Colab:
      // Shift+Enter runs it and moves on, Enter goes into its editor
      tabIndex={-1}
      onFocusCapture={onSelect}
      onMouseDown={onSelect}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget || e.key !== "Enter") return;
        e.preventDefault();
        if (e.shiftKey) onNext();
        else if (isMd) onMdEdit(true);
        else e.currentTarget.querySelector<HTMLTextAreaElement>(".nb-src textarea")?.focus();
      }}
    >
      <div className={cn("nb-gut", mark === "running" && "run")} aria-hidden="true">
        {gut}
      </div>
      <div className="flex min-w-0 flex-col gap-1.5">
        {isMd && !editingMd ? (
          <div
            ref={mdRef}
            className="nb-md"
            role="button"
            tabIndex={0}
            title="Double-click (or Enter) to edit"
            onDoubleClick={() => onMdEdit(true)}
            onKeyDown={(e) => {
              if (e.key !== "Enter") return;
              e.preventDefault();
              if (e.shiftKey) onNext();
              else onMdEdit(true);
            }}
          >
            {source.trim() ? <Markdown>{source}</Markdown> : <span className="text-muted">Empty Markdown cell: double-click to write.</span>}
            {selected && tools}
          </div>
        ) : (
          <div className="nb-src">
            {selected || editingMd ? (
              <Suspense fallback={<Highlighted text={source} />}>
                <CodeEditor
                  path={cellPath}
                  value={source}
                  onChange={onEdit}
                  label={`Cell ${index + 1}`}
                  autoHeight
                  autoFocus={editingMd || focus}
                  language={isMd ? "markdown" : "python"}
                  onShiftEnter={onNext}
                />
              </Suspense>
            ) : (
              <button type="button" className="nb-ro-btn" aria-label={`Edit cell ${index + 1}`} onClick={onSelect}>
                <Highlighted text={source} />
              </button>
            )}
            {selected && tools}
          </div>
        )}
        {isMd && editingMd && (
          <div className="flex gap-2">
            <Button size="sm" variant="ghost" onClick={() => onMdEdit(false)}>
              Done
            </Button>
          </div>
        )}
        {mark && MARK_NOTE[mark] && (
          <span className="nb-note" data-testid="nb-mark-note">
            {MARK_NOTE[mark]}
          </span>
        )}
        {mark === "stale" && (
          <span className="nb-note" data-testid="nb-mark-note">
            <span className="stale-tag">stale</span> · from a kernel that was lost; its variables are gone
          </span>
        )}
        {!!c.outputs?.length && (
          <div className="nb-outs" data-testid="nb-outputs">
            {c.outputs.map((o, i) => (
              <OutputView key={i} o={o} pip={pip} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
