/** The experiment workspace (docs/phases/M9a.md §9.11): any file of an experiment full screen, Colab-style,
 * with a pane listing the experiment folder and its attached volumes. Notebooks open in the notebook editor;
 * text in the code editor (saved as you type when PaperPath edits it); images as a preview; anything else
 * as a card with its paths. Run stays on the experiment page: "Run…" saves what's typed and goes there. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFocusOn } from "../../lib/focusBeat";
import { Link, useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { Menu as MenuIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { SourceMarks, sourceLine, FilePane } from "../../components/journal/FilePane";
import { ImageView, OtherCard, TextFile, type Source } from "../../components/journal/FileView";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { NameInput, RenameButton } from "../../components/ui/inline-name";
import { QueryState } from "../../components/ui/state";
import { ApiError } from "../../lib/api";
import { journal, type Experiment } from "../../lib/journal";
import { notebooks } from "../../lib/notebooks";
import { useSSE } from "../../lib/sse";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { cn } from "../../lib/utils";
import { volumes } from "../../lib/volumes";
import { ancestors, rowId, workspace, type Place } from "../../lib/workspace";
import { NotebookEditor, type FileHandle, type SaveStatus } from "./Notebook";

const paneKey = (eid: string) => `pp-ws-pane:${eid}`;
function readPane(eid: string): boolean {
  try {
    return localStorage.getItem(paneKey(eid)) !== "closed";
  } catch {
    return true;
  }
}
function writePane(eid: string, on: boolean) {
  try {
    localStorage.setItem(paneKey(eid), on ? "open" : "closed");
  } catch {
    /* storage blocked: the pane just starts open next time */
  }
}

/** The file a bare /files opens: main.py, else the first file PaperPath edits (as the Files card did). */
export function defaultFile(e: Pick<Experiment, "files">): string {
  const editable = e.files.filter((f) => f.editable);
  return editable.find((f) => f.path === "main.py")?.path ?? editable[0]?.path ?? "";
}

export function WorkspacePage() {
  const { expId } = useParams({ from: "/journal/$expId/files" });
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["journal", "experiment", expId], queryFn: () => journal.get(expId) });
  useFocusOn({ experiment_id: expId }); // workspace and notebook time is experiment time (M15)
  useSSE(
    (ev) => {
      const id = (ev as { experiment_id?: string }).experiment_id;
      if (ev.type === "volumes.changed") {
        void qc.invalidateQueries({ queryKey: ["ws-vol"] });
        void qc.invalidateQueries({ queryKey: ["volumes"] });
      }
      if (id && id !== expId) return;
      void qc.invalidateQueries({ queryKey: ["journal", "experiment", expId] });
      void qc.invalidateQueries({ queryKey: ["ws-tree", expId] });
      void qc.invalidateQueries({ queryKey: ["ws-entry", expId] });
    },
    ["journal.changed", "volumes.changed", "notebook.renamed", "notebook.kernel", "impl.env"],
  );
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {q.data && <Workspace e={q.data} />}
    </QueryState>
  );
}

function Workspace({ e }: { e: Experiment }) {
  const search = useSearch({ from: "/journal/$expId/files" });
  const vol = search.vol;
  const path = search.path ?? (vol ? "" : defaultFile(e));
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const narrow = useMediaQuery("(max-width: 760px)");
  const desktop = useQuery({ queryKey: ["volumes"], queryFn: volumes.list }).data?.desktop ?? false;

  // ---- the pane: shown or hidden (kept per experiment), and which folders are open (this visit only) ----
  const [paneOn, setPaneOn] = useState(() => readPane(e.id));
  const [drawer, setDrawer] = useState(false);
  const shown = narrow ? drawer : paneOn;
  const toggle = useCallback(() => {
    if (narrow) setDrawer((d) => !d);
    else
      setPaneOn((on) => {
        writePane(e.id, !on);
        return !on;
      });
  }, [narrow, e.id]);
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.metaKey || ev.ctrlKey) && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === "b") {
        ev.preventDefault();
        ev.stopPropagation();
        toggle();
      }
    };
    window.addEventListener("keydown", onKey, true); // before Monaco, which would take ⌘B
    return () => window.removeEventListener("keydown", onKey, true);
  }, [toggle]);
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  // the open file's folders are opened in the pane
  useEffect(() => {
    const add = [...(vol ? [`vol:${vol}`] : []), ...ancestors(path).map((a) => rowId(vol, a))];
    setOpen((s) => (add.every((x) => s.has(x)) ? s : new Set([...s, ...add])));
  }, [vol, path]);
  const onToggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  // ---- the open file ----
  const handle = useRef<FileHandle | null>(null);
  const [status, setStatus] = useState<SaveStatus>("saved");
  const [live, setLive] = useState(false);
  const onNbState = useCallback((s: { status: SaveStatus; live: boolean }) => {
    setStatus(s.status);
    setLive(s.live);
  }, []);
  const entry = useQuery({
    queryKey: ["ws-entry", e.id, vol ?? "", path],
    queryFn: async () => {
      if (vol) {
        const r = await workspace.volEntry(vol, path);
        return { root: r.root, entry: r.entry, vol: r };
      }
      const r = await workspace.entry(e.id, path);
      return { root: r.root, entry: r.entry, vol: null };
    },
    enabled: Boolean(path) || Boolean(vol),
    retry: false,
  });
  const go = (p: string, v?: string, replace = false) => {
    void navigate({ to: "/journal/$expId/files", params: { expId: e.id }, search: { path: p, ...(v ? { vol: v } : {}) }, replace });
    if (narrow) setDrawer(false);
  };
  const ent = entry.data?.entry;
  const src: Source | null = !entry.data ? null : entry.data.vol ? { kind: "vol", vid: entry.data.vol.volume_id, n: entry.data.vol.n, name: entry.data.vol.name } : { kind: "exp", eid: e.id };
  const place: Place | null = !entry.data ? null : entry.data.vol ? { kind: "vol", root: entry.data.root, env_name: entry.data.vol.env_name, name: entry.data.vol.name } : { kind: "exp", root: entry.data.root };

  // ---- rename, create ----
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["journal", "experiment", e.id] });
    void qc.invalidateQueries({ queryKey: ["ws-tree", e.id] });
  };
  const rename = async (from: string, name: string) => {
    if (!vol && from === path && handle.current?.rename) {
      // a notebook renames itself: its saves go first, and it moves the address
      await handle.current.rename(name);
      refresh();
      return;
    }
    if (!vol && from === path) await handle.current?.settle();
    const r = await journal.renameFile(e.id, from, name);
    const cached = qc.getQueryData<{ path: string; text: string }>(["journal", "file", e.id, from]);
    if (cached) qc.setQueryData(["journal", "file", e.id, r.path], { ...cached, path: r.path });
    qc.removeQueries({ queryKey: ["journal", "file", e.id, from], exact: true });
    refresh();
    if (!vol && from === path && r.path !== from) go(r.path, undefined, true);
    toast(r.path.endsWith(".ipynb") ? `Renamed to ${r.path}. Its past sessions and journal entries moved with it.` : `Renamed to ${r.path}`);
  };
  const create = async (kind: "file" | "notebook", name: string) => {
    if (kind === "notebook") {
      const r = await notebooks.create(e.id, name);
      refresh();
      go(r.path);
      return;
    }
    if (e.files.some((f) => f.path === name)) throw new Error(`“${name}” already exists.`);
    await journal.writeFile(e.id, name, "");
    refresh();
    go(name);
  };
  const [renaming, setRenaming] = useState(false);
  useEffect(() => setRenaming(false), [vol, path]);

  const toRun = async () => {
    await handle.current?.settle();
    void navigate({ to: "/journal/$expId", params: { expId: e.id }, hash: "run" });
  };
  const runLabel = e.command.replace(/^python3?\s+/, "").trim();

  const shownName = vol && entry.data?.vol ? `${entry.data.vol.name}/${path}` : path;
  const renamable = !vol && ent?.renamable;
  const statusText = ent?.kind === "notebook" ? (status === "saving" ? "saving…" : status === "error" ? "not saved: retrying on the next edit" : "saved") : status === "saving" ? "Saving…" : status === "error" ? "Couldn't save" : "Saved";
  const pane = (
    <FilePane
      e={e}
      current={rowId(vol, path)}
      open={open}
      onToggle={onToggle}
      onOpen={(p, v) => go(p, v)}
      onRename={rename}
      onCreate={create}
      onHide={toggle}
      desktop={desktop}
    />
  );
  const missing = entry.error instanceof ApiError && entry.error.status === 404;
  return (
    <div className="grid h-full min-h-0 grid-rows-[auto_minmax(0,1fr)]" data-testid="workspace">
      <div className="flex min-w-0 items-center gap-2 border-b border-line bg-surface px-3 py-2">
        <Button size="sm" variant="ghost" aria-label={shown ? "Hide files" : "Show files"} title="Files (⌘B)" onClick={toggle} data-testid="pane-toggle">
          <MenuIcon size={15} strokeWidth={1.6} aria-hidden="true" />
        </Button>
        <span className="min-w-0 shrink truncate whitespace-nowrap text-[12.5px] text-muted">
          <Link to="/journal/$expId" params={{ expId: e.id }} className="text-inherit hover:underline" data-testid="ws-back">
            ← {e.title}
          </Link>{" "}
          /
        </span>
        {renaming && ent ? (
          <NameInput
            value={ent.name}
            label={ent.kind === "notebook" ? "New name for this notebook" : "New name for this file"}
            verb="rename"
            note={ent.kind === "notebook" ? ".ipynb is added" : undefined}
            onSave={(n) => rename(path, n).then(() => setRenaming(false))}
            onCancel={() => setRenaming(false)}
            className="w-[min(380px,60vw)]"
          />
        ) : (
          <span className="flex min-w-0 items-center gap-1">
            <h1 className="m-0 min-w-0 truncate font-mono text-[14px] font-semibold">{shownName || "Files"}</h1>
            {renamable && <RenameButton always label={ent?.kind === "notebook" ? "Rename notebook" : "Rename file"} onClick={() => setRenaming(true)} disabled={ent?.kind === "notebook" && live} reason="Stop the kernel first" />}
          </span>
        )}
        {ent && src?.kind === "exp" && (ent.kind === "notebook" || (ent.kind === "text" && ent.editable)) && (
          <span className={cn("whitespace-nowrap text-[12px]", status === "error" ? "text-bad" : "text-muted")} data-testid={ent.kind === "notebook" ? "nb-status" : "save-state"}>
            {statusText}
          </span>
        )}
        {ent?.source && src?.kind === "exp" && (
          <span className="flex min-w-0 items-center gap-1 truncate text-[12px] text-muted" data-testid="file-source">
            <SourceMarks src={ent.source} />
            {ent.source.deleted || !ent.source.available ? (
              <span className="truncate">{sourceLine(ent.source)}</span>
            ) : (
              <Link to="/journal/$expId/files" params={{ expId: ent.source.experiment_id }} search={{ path: ent.source.path }} className="truncate hover:underline">
                {sourceLine(ent.source)}
              </Link>
            )}
          </span>
        )}
        <span className="flex-1" />
        <Button size="sm" variant="ghost" onClick={() => void toRun()} title={`Saves, then opens Run on the experiment page (${e.command})`} data-testid="ws-run">
          Run {runLabel.length > 24 ? "" : runLabel}…
        </Button>
      </div>
      <div className={cn("grid min-h-0", !narrow && shown ? "grid-cols-[280px_minmax(0,1fr)]" : "grid-cols-[minmax(0,1fr)]")}>
        {shown && !narrow && <div className="min-h-0 border-r border-line">{pane}</div>}
        {shown && narrow && (
          <>
            <div className="fixed inset-0 z-[39] bg-black/30" onClick={() => setDrawer(false)} aria-hidden="true" />
            <div className="fixed inset-y-0 left-0 z-40 w-[min(320px,88vw)] shadow-[var(--shadow)]">{pane}</div>
          </>
        )}
        <main className="min-h-0 min-w-0 overflow-auto" aria-label="File">
          {!path && !vol ? (
            <Pick text="No files yet. Make one with + File or + Notebook." />
          ) : missing ? (
            <Pick text="That file isn't there any more. Pick another in Files." />
          ) : (
            <QueryState pending={entry.isPending} error={missing ? null : entry.error}>
              {ent && src && place && (
                <>
                  {ent.kind === "dir" && <Pick text="A folder: pick a file in it." />}
                  {ent.kind === "notebook" && src.kind === "exp" && <NotebookEditor key={path} expId={e.id} path={path} handle={handle} onState={onNbState} />}
                  {(ent.kind === "text" || (ent.kind === "notebook" && src.kind === "vol")) && <TextFile key={rowId(vol, path)} src={src} entry={ent} e={e} place={place} handle={handle} onStatus={setStatus} />}
                  {ent.kind === "image" && <ImageView key={rowId(vol, path)} src={src} entry={ent} place={place} />}
                  {ent.kind === "other" && <OtherCard key={rowId(vol, path)} src={src} entry={ent} place={place} />}
                </>
              )}
            </QueryState>
          )}
        </main>
      </div>
    </div>
  );
}

function Pick({ text }: { text: string }) {
  return <p className="mx-auto mt-12 max-w-[420px] px-4 text-center text-[13px] text-muted">{text}</p>;
}
