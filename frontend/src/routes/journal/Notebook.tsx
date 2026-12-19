/** A notebook on its own page (docs/phases/M9b.md §9b.5): one editor for the cell you're in, the others as
 * highlighted text; Markdown cells rendered by the app's Markdown; outputs as the server made them safe.
 * Edits go to the server as cell operations (by cell id), so a change made in Jupyter isn't overwritten. */
import { Link, useParams, useSearch } from "@tanstack/react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Code2, Trash2, Type } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Markdown } from "../../components/ai/markdown";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { QueryState } from "../../components/ui/state";
import { journal } from "../../lib/journal";
import { moveTarget, nbKey, newCellId, notebooks, useNotebook, type Cell, type CellOp, type NotebookView, type Output } from "../../lib/notebooks";
import { cn } from "../../lib/utils";

const CodeEditor = lazy(() => import("../../components/impl/CodeEditor"));
const SAVE_MS = 600;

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

function OutputView({ o }: { o: Output }) {
  switch (o.k) {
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

export function NotebookPage() {
  const { expId } = useParams({ strict: false }) as { expId: string };
  const { path = "" } = useSearch({ strict: false }) as { path?: string };
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const exp = useQuery({ queryKey: ["journal", "experiment", expId], queryFn: () => journal.get(expId) });
  const nb = useNotebook(expId, path);
  const [sel, setSel] = useState<string | null>(null);
  const [mdEdit, setMdEdit] = useState<string | null>(null);
  const [local, setLocal] = useState<Record<string, string>>({}); // sources typed but not yet sent
  const [status, setStatus] = useState<"saved" | "saving" | "error">("saved");
  const timers = useRef<Record<string, number>>({});
  const chain = useRef<Promise<unknown>>(Promise.resolve());

  const cells = nb.data?.cells ?? [];
  const ids = cells.map((c) => c.id);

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

  /** Pending source edits, sent now (before a structural change, so order holds). */
  const flush = useCallback((): CellOp[] => {
    const ops: CellOp[] = [];
    for (const [id, t] of Object.entries(timers.current)) {
      window.clearTimeout(t);
      delete timers.current[id];
      if (local[id] !== undefined) ops.push({ op: "set_source", id, source: local[id] });
    }
    return ops;
  }, [local]);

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
    if (type === "markdown") setMdEdit(id);
  };
  const next = (id: string) => {
    const i = ids.indexOf(id);
    setMdEdit(null);
    if (i >= 0 && i < ids.length - 1) setSel(ids[i + 1]);
    else add(id, "code");
  };

  useEffect(() => {
    if (!sel && ids.length) setSel(ids[0]);
  }, [ids, sel]);
  useEffect(() => () => Object.values(timers.current).forEach((t) => window.clearTimeout(t)), []);

  const title = exp.data?.title ?? "Experiment";
  return (
    <div className="wrap" data-testid="notebook-page">
      <div className="flex flex-col gap-1.5">
        <nav className="text-[12.5px] text-muted" aria-label="Breadcrumb">
          <Link to="/journal" className="hover:underline">
            Journal
          </Link>{" "}
          /{" "}
          <Link to="/journal/$expId" params={{ expId }} className="hover:underline">
            {title}
          </Link>{" "}
          / notebook
        </nav>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex items-baseline gap-2.5">
            <h1 className="font-mono text-[22px]">{path}</h1>
            <span className={cn("text-[12.5px]", status === "error" ? "text-bad" : "text-muted")} data-testid="nb-status">
              {status === "saving" ? "saving…" : status === "error" ? "not saved: retrying on the next edit" : "saved"}
            </span>
          </div>
          <span className="text-[12.5px] text-muted">A real .ipynb in the experiment folder: it opens in Jupyter too.</span>
        </div>
      </div>
      <QueryState pending={nb.isPending} error={nb.error}>
        <div className="nb-cells" aria-label="Cells" data-testid="nb-cells">
          {cells.map((c, i) => (
            <CellView
              key={c.id}
              c={c}
              index={i}
              source={local[c.id] ?? c.source}
              selected={sel === c.id}
              editingMd={mdEdit === c.id}
              cellPath={`nb/${expId}/${path}/${c.id}`}
              onSelect={() => setSel(c.id)}
              onEdit={(v) => edit(c.id, v)}
              onNext={() => next(c.id)}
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
        <div className="flex justify-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => add(ids[ids.length - 1] ?? null, "code")} data-testid="nb-add-code">
            + Code
          </Button>
          <Button size="sm" variant="ghost" onClick={() => add(ids[ids.length - 1] ?? null, "markdown")} data-testid="nb-add-md">
            + Markdown
          </Button>
        </div>
      </QueryState>
    </div>
  );
}

function CellView({
  c,
  index,
  source,
  selected,
  editingMd,
  cellPath,
  onSelect,
  onEdit,
  onNext,
  onMdEdit,
  onMove,
  onDelete,
  onType,
}: {
  c: Cell;
  index: number;
  source: string;
  selected: boolean;
  editingMd: boolean;
  cellPath: string;
  onSelect: () => void;
  onEdit: (v: string) => void;
  onNext: () => void;
  onMdEdit: (on: boolean) => void;
  onMove: (dir: -1 | 1) => void;
  onDelete: () => void;
  onType: (t: "code" | "markdown") => void;
}) {
  const isMd = c.type === "markdown";
  const tools = (
    <div className="nb-tools" role="toolbar" aria-label={`Cell ${index + 1}`}>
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
  return (
    <div className={cn("nb-cell", selected && "sel")} data-cell={c.id} data-type={c.type} onFocusCapture={onSelect} onMouseDown={onSelect}>
      <div className="nb-gut" aria-hidden="true">
        {isMd ? "" : `[${c.execution_count ?? " "}]`}
      </div>
      <div className="flex min-w-0 flex-col gap-1.5">
        {isMd && !editingMd ? (
          <div
            className="nb-md"
            role="button"
            tabIndex={0}
            title="Double-click (or Enter) to edit"
            onDoubleClick={() => onMdEdit(true)}
            onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), onMdEdit(true))}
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
                  autoFocus={editingMd}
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
        {!!c.outputs?.length && (
          <div className="nb-outs" data-testid="nb-outputs">
            {c.outputs.map((o, i) => (
              <OutputView key={i} o={o} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
