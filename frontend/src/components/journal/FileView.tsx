/** What the experiment workspace shows for one file (docs/phases/M9a.md §9.11): text in the editor (saved as
 * you type when PaperPath edits it, else read-only with why), an image's preview, or, for anything else, its
 * size and paths with Copy and Show in Finder. A notebook is the notebook editor (routes/journal/Notebook). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef, useState, type MutableRefObject } from "react";
import { ApiError } from "../../lib/api";
import { bytes } from "../../lib/impl";
import { journal, type Experiment } from "../../lib/journal";
import { useSSE } from "../../lib/sse";
import { copyText, pathsFor, workspace, type Place, type TreeEntry } from "../../lib/workspace";
import type { FileHandle, SaveStatus } from "../../routes/journal/Notebook";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Card } from "../ui/card";
import { ErrorText } from "../ui/field";
import { QueryState } from "../ui/state";

const CodeEditor = lazy(() => import("../impl/CodeEditor"));
const SAVE_MS = 600;

/** Where the open file lives: the experiment, or a volume's version `n`. */
export type Source = { kind: "exp"; eid: string } | { kind: "vol"; vid: string; n: number; name: string };

/** Why a file can't be changed here, for the banner over it. */
function readOnlyWhy(src: Source): string {
  return src.kind === "vol"
    ? `Read-only: v${src.n} of ${src.name} is a saved version. Change it with Add files, or write to it from a read-write run.`
    : "Read-only: written by runs.";
}

export function ReadOnlyBanner({ src }: { src: Source }) {
  return (
    <div className="border-b border-line bg-warn-weak px-3.5 py-1.5 text-[12.5px] text-warn" data-testid="ws-read-only">
      {readOnlyWhy(src)}
    </div>
  );
}

/** A requirement line's package name, canonical (PEP 503), as the server compares them. */
const reqName = (line: string) =>
  line
    .trim()
    .split(/[\s[<>=!~;#@]/)[0]
    .replace(/[-_.]+/g, "-")
    .toLowerCase();

/** Lines a live install added to requirements.txt (docs/phases/M9b.md §9b.13), into text being edited: each one whose package
 * isn't in the text yet is appended; everything typed stays. */
export function mergeRequirements(text: string, added: string[]): string {
  const have = new Set(text.split("\n").map(reqName).filter(Boolean));
  const extra = added.filter((l) => reqName(l) && !have.has(reqName(l)));
  if (!extra.length) return text;
  return (text && !text.endsWith("\n") ? `${text}\n` : text) + extra.join("\n") + "\n";
}

/** A text file. Editable ones save 600 ms after you stop typing, one save at a time, and what's typed is sent
 * when the file is left (another file picked) or settled (before a rename or a run). An open requirements.txt follows lines a
 * live install adds: with nothing unsaved it shows the file as it is now; with an edit pending, the lines are appended to it and
 * it's saved, so neither is lost. */
export function TextFile({
  src,
  entry,
  e,
  place,
  handle,
  onStatus,
}: {
  src: Source;
  entry: TreeEntry;
  e: Experiment;
  place: Place;
  handle: MutableRefObject<FileHandle | null>;
  onStatus: (s: SaveStatus) => void;
}) {
  const qc = useQueryClient();
  const path = entry.path;
  const key = src.kind === "exp" ? ["journal", "file", src.eid, path] : ["volume-file", src.vid, src.n, path];
  const body = useQuery({
    queryKey: key,
    queryFn: () => (src.kind === "exp" ? journal.readFile(src.eid, path) : workspace.volFile(src.vid, path, src.n)),
    retry: false,
    refetchOnWindowFocus: false,
  });
  const editable = src.kind === "exp" && Boolean(entry.editable);
  const [text, setText] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<unknown>(null);
  const timer = useRef<number | undefined>(undefined);
  const pending = useRef<string | null>(null); // typed, its save not sent yet
  const inflight = useRef<Promise<unknown>>(Promise.resolve()); // saves go one at a time, in order
  const onStatusRef = useRef(onStatus);
  onStatusRef.current = onStatus;

  const send = (v: string) => {
    if (src.kind !== "exp") return inflight.current;
    onStatusRef.current("saving");
    inflight.current = inflight.current
      .then(() => journal.writeFile(src.eid, path, v))
      .then(() => {
        qc.setQueryData(["journal", "file", src.eid, path], { path, text: v });
        if (path === "requirements.txt") void qc.invalidateQueries({ queryKey: ["journal", "experiment", src.eid] });
        setSaveError(null);
        onStatusRef.current("saved");
      })
      .catch((err: unknown) => {
        setSaveError(err);
        onStatusRef.current("error");
      });
    return inflight.current;
  };
  /** Send what's typed now and wait for every save. */
  const settle = () => {
    window.clearTimeout(timer.current);
    const p = pending.current;
    pending.current = null;
    if (p !== null) void send(p);
    return inflight.current;
  };
  handle.current = { settle };
  useEffect(() => {
    onStatusRef.current("saved");
    return () => void settle(); // leaving the file: what's typed still goes out
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one file per mount (the workspace keys it by path)
  }, []);
  useSSE(
    (ev) => {
      const r = ev as { experiment_id?: string; added?: string[] };
      if (src.kind !== "exp" || path !== "requirements.txt" || !editable || r.experiment_id !== src.eid) return;
      if (pending.current === null) {
        setText(null);
        void qc.invalidateQueries({ queryKey: key });
        return;
      }
      const next = mergeRequirements(pending.current, r.added ?? []);
      if (next !== pending.current) {
        setText(next);
        pending.current = next;
        void settle();
      }
    },
    ["experiment.requirements"],
  );
  const onChange = (v: string) => {
    setText(v);
    pending.current = v;
    onStatusRef.current("saving");
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void settle(), SAVE_MS);
  };

  const err = body.error;
  if (err instanceof ApiError && (err.status === 415 || err.status === 413)) {
    return <OtherCard src={src} entry={entry} place={place} reason={err.status === 413 ? "Over 1 MB: too big to show here." : undefined} />;
  }
  const dropped = src.kind === "exp" && path === "requirements.txt" ? e.env.dropped : [];
  return (
    <div className="flex h-full min-h-0 flex-col">
      {!editable && <ReadOnlyBanner src={src} />}
      {dropped.length > 0 && (
        <div className="border-b border-line p-2" data-testid="dropped-reqs">
          <Callout tone="warn">
            <span>
              Not used:{" "}
              {dropped.map((d) => (
                <code key={d} className="mr-1">
                  {d}
                </code>
              ))}
              . Only plain package lines are installed; index, URL and path lines are dropped.
            </span>
          </Callout>
        </div>
      )}
      <div className="min-h-0 flex-1 bg-[var(--code-bg)]">
        <QueryState pending={body.isPending} error={body.error}>
          <Suspense fallback={<div className="p-3 text-[13px] text-muted">Loading the editor…</div>}>
            <CodeEditor
              path={src.kind === "exp" ? `exp/${src.eid}/${path}` : `vol/${src.vid}/v${src.n}/${path}`}
              value={text ?? body.data?.text ?? ""}
              onChange={editable ? onChange : undefined}
              readOnly={!editable}
              readOnlyMessage={readOnlyWhy(src)}
              label={path}
            />
          </Suspense>
        </QueryState>
      </div>
      {saveError ? (
        <div className="border-t border-line px-3 py-1.5">
          <ErrorText error={saveError} />
        </div>
      ) : null}
    </div>
  );
}

/** An image, fetched with the token header and shown from a blob URL. */
export function ImageView({ src, entry, place }: { src: Source; entry: TreeEntry; place: Place }) {
  const q = useQuery({
    queryKey: ["ws-image", src.kind === "exp" ? src.eid : `${src.vid}/v${src.n}`, entry.path],
    queryFn: () => (src.kind === "exp" ? workspace.image(src.eid, entry.path) : workspace.volImage(src.vid, entry.path, src.n)),
    retry: false,
    staleTime: Infinity,
  });
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!q.data) return;
    const u = URL.createObjectURL(q.data);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [q.data]);
  if (q.error instanceof ApiError && (q.error.status === 413 || q.error.status === 415)) return <OtherCard src={src} entry={entry} place={place} reason="Too big to preview here." />;
  return (
    <div className="flex h-full min-h-0 flex-col">
      {entry.read_only && <ReadOnlyBanner src={src} />}
      <div className="flex min-h-0 flex-1 items-start justify-center overflow-auto p-6">
        <QueryState pending={q.isPending} error={q.error}>
          {url && (
            <figure className="m-0 flex max-w-full flex-col items-center gap-2">
              <img src={url} alt={entry.name} className="max-h-[75vh] max-w-full rounded-[var(--radius-control)] border border-line bg-surface" data-testid="ws-image" />
              <figcaption className="text-[12px] text-muted">
                {entry.path} · {bytes(entry.size ?? 0)}
              </figcaption>
            </figure>
          )}
        </QueryState>
      </div>
    </div>
  );
}

/** Copy one of a row's paths, saying what was copied. */
export function useCopy() {
  const toast = useToast((s) => s.show);
  return async (text: string, what: string) => {
    const ok = await copyText(text);
    toast(ok ? `Copied the ${what}: ${text.length > 70 ? `${text.slice(0, 67)}…` : text}` : `Couldn't copy: ${text}`);
  };
}

/** Show a file or folder in Finder (the experiment's, or a volume version's). */
export function reveal(src: Source, path: string) {
  return src.kind === "exp" ? workspace.reveal(src.eid, path) : workspace.volReveal(src.vid, path, src.n);
}

/** Anything that isn't shown here: its size and both paths, Copy and Show in Finder. */
export function OtherCard({ src, entry, place, reason }: { src: Source; entry: TreeEntry; place: Place; reason?: string }) {
  const copy = useCopy();
  const toast = useToast((s) => s.show);
  const p = pathsFor(place, entry);
  return (
    <div className="flex h-full min-h-0 flex-col">
      {entry.read_only && <ReadOnlyBanner src={src} />}
      <div className="mx-auto w-full max-w-[560px] px-4 py-10">
        <Card className="min-w-0 gap-3" data-testid="ws-other">
          <b className="break-all font-mono text-[14px]">{entry.name}</b>
          <span className="text-[13px] text-muted">{reason ?? `Can't be shown here (${bytes(entry.size ?? 0)}, not text).`}</span>
          <dl className="m-0 grid grid-cols-[110px_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
            <dt className="text-muted">In code</dt>
            <dd className="m-0 break-all font-mono text-[12px]" data-testid="ws-code-path">
              {p.code}
              {p.macOnly && <span className="ml-1 font-sans text-[11px] text-muted">(this Mac only)</span>}
            </dd>
            <dt className="text-muted">On this Mac</dt>
            <dd className="m-0 break-all font-mono text-[12px]">{p.mac}</dd>
          </dl>
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" onClick={() => void copy(p.code, p.macOnly ? "full path (this Mac only)" : "path for code")} data-testid="ws-copy-code">
              Copy path for code
            </Button>
            <Button size="sm" variant="ghost" onClick={() => reveal(src, entry.path).catch((err: unknown) => toast(err instanceof Error ? err.message : "Couldn't open Finder."))}>
              Show in Finder
            </Button>
          </div>
        </Card>
      </div>
    </div>
  );
}
