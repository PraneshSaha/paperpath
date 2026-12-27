/** The experiment workspace's file pane (docs/phases/M9a.md §9.11), Colab-style: the experiment folder (the
 * working folder of its runs and kernels) and each attached volume's newest version, folders collapsed and
 * opened one at a time, a page of 200 entries with "Show more". Each row's ⋯ (or right-click) menu copies its
 * path for code or its full path, opens, renames, adds files to a volume, or shows it in Finder. */
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { ChevronDown, ChevronRight, Database, GitFork, MoreHorizontal } from "lucide-react";
import { useState, type MouseEvent, type ReactNode } from "react";
import { bytes } from "../../lib/impl";
import type { Experiment } from "../../lib/journal";
import { cn } from "../../lib/utils";
import { volumes, type ExpVolume } from "../../lib/volumes";
import { pathsFor, rowId, type Listing, type Place, type TreeEntry, type VolListing } from "../../lib/workspace";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Label } from "../ui/card";
import { NameInput } from "../ui/inline-name";
import { MenuItem, MenuList } from "../ui/menu";
import { Popover, anchorOf, type Anchor } from "../ui/popover";
import { AddFilesDrawer } from "../volumes/AddFiles";
import { AttachVolumeMenu } from "../volumes/ExperimentVolumes";
import { reveal, useCopy, type Source } from "./FileView";
import { ICON, TreeDir, TreeRow, type TreeSource } from "./FileTree";

export interface PaneProps {
  e: Experiment;
  /** the open file's row id (an experiment path, or "vol:<id>/<path>") */
  current: string;
  open: Set<string>;
  onToggle: (id: string) => void;
  onOpen: (path: string, vol?: string) => void;
  /** rename a row of the experiment folder (the workspace saves the open file first) */
  onRename: (path: string, name: string) => Promise<unknown>;
  onCreate: (kind: "file" | "notebook", name: string) => Promise<unknown>;
  onHide: () => void;
  /** whether Finder can be opened (macOS) */
  desktop: boolean;
}

export function FilePane(p: PaneProps) {
  const [adding, setAdding] = useState<null | "file" | "notebook">(null);
  const [warning, setWarning] = useState<string | null>(null);
  const all = useQuery({ queryKey: ["volumes"], queryFn: volumes.list });
  return (
    <aside className="flex h-full min-h-0 flex-col bg-surface" aria-label="Files" data-testid="file-pane">
      <div className="flex items-center gap-1 border-b border-line py-1.5 pl-3 pr-1.5">
        <span className="mr-auto">
          <Label>Files</Label>
        </span>
        <Button size="sm" variant="ghost" onClick={() => setAdding("file")} data-testid="new-file">
          + File
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setAdding("notebook")} data-testid="new-notebook">
          + Notebook
        </Button>
        <Button size="sm" variant="ghost" aria-label="Hide files" title="Hide files (⌘B)" onClick={p.onHide}>
          «
        </Button>
      </div>
      {adding && (
        <div className="border-b border-line p-2">
          <NameInput
            key={adding}
            label={adding === "notebook" ? "New notebook name" : "New file name"}
            verb="create"
            placeholder={adding === "notebook" ? "explore-data" : "utils.py"}
            note={adding === "notebook" ? ".ipynb is added" : undefined}
            onSave={(n) => p.onCreate(adding, n).then(() => setAdding(null))}
            onCancel={() => setAdding(null)}
          />
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto pb-4 pt-1" role="tree" aria-label="Experiment files">
        <Section title="Experiment">
          <span className="rounded-full bg-surface-2 px-1.5 font-mono text-[10.5px] normal-case tracking-normal text-muted" title={`${p.e.folder}: the working folder of its runs and kernels`}>
            cwd
          </span>
        </Section>
        <PaneDir pane={p} source={{ kind: "exp", eid: p.e.id }} place={{ kind: "exp", root: p.e.folder }} dir="" depth={0} />
        <Section title="Volumes" />
        {p.e.volumes.length > 0 && <p className="m-0 px-3 pb-1 text-[11.5px] text-muted">Newest versions. A running kernel keeps the version it started with.</p>}
        {p.e.volumes.map((v) => (
          <VolumeRoot key={v.volume_id} pane={p} v={v} desktop={p.desktop} full={all.data?.volumes.find((x) => x.id === v.volume_id)} />
        ))}
        <div className="px-2 pt-1">
          <AttachVolumeMenu e={p.e} trigger="+ Attach a volume…" onWarning={setWarning} testId="pane-attach" />
          {warning && <p className="m-0 px-1 text-[12px] text-warn">{warning}</p>}
        </div>
      </div>
    </aside>
  );
}

function Section({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex items-center gap-1.5 px-3 pb-1 pt-2.5">
      <Label>{title}</Label>
      {children}
    </div>
  );
}

/** A folder of the experiment or of a volume's version, drawn with the pane's rows (`TreeDir` pages it). */
function PaneDir({ pane, source, place, dir, depth }: { pane: PaneProps; source: TreeSource; place: Place; dir: string; depth: number }) {
  const vol = source.kind === "vol" ? source.vid : undefined;
  return (
    <TreeDir
      source={source}
      dir={dir}
      depth={depth}
      isOpen={(x) => pane.open.has(rowId(vol, x.path))}
      renderRow={(x, d, listing: Listing) => {
        const vl = source.kind === "vol" ? (listing as VolListing) : undefined;
        const at: Place = vl ? { kind: "vol", root: vl.root, env_name: vl.env_name, name: vl.name } : place;
        const src: Source = source.kind === "exp" ? source : { kind: "vol", vid: source.vid, n: vl?.n ?? 0, name: vl?.name ?? "" };
        return <PaneRow pane={pane} entry={x} id={rowId(vol, x.path)} depth={d} place={at} src={src} vol={vol} />;
      }}
    />
  );
}

function VolumeRoot({ pane, v, full, desktop }: { pane: PaneProps; v: ExpVolume; full?: import("../../lib/volumes").Volume; desktop: boolean }) {
  const id = `vol:${v.volume_id}`;
  const on = pane.open.has(id);
  const [adding, setAdding] = useState(false);
  const toast = useToast((s) => s.show);
  const copy = useCopy();
  const [anchor, setAnchor] = useState<Anchor | null>(null);
  const place: Place = { kind: "vol", root: "", env_name: v.env_name, name: v.name };
  const code = pathsFor(place, { path: "", in_snapshot: false }).code;
  const empty = v.latest == null;
  return (
    <div role="none">
      <div
        className={cn("group flex h-[28px] items-center gap-1 pl-2 pr-1 font-mono text-[12.5px] hover:bg-surface-2", anchor && "bg-surface-2")}
        role="treeitem"
        aria-expanded={on}
        aria-selected={false}
        data-testid="pane-volume"
        data-name={v.name}
        onContextMenu={(ev) => (ev.preventDefault(), setAnchor(pointAnchor(ev)))}
      >
        <button type="button" className="flex min-w-0 flex-1 items-center gap-1 text-left" onClick={() => !empty && pane.onToggle(id)} disabled={empty} title={empty ? "No version yet" : undefined}>
          <span className="w-4 shrink-0 text-muted">{empty ? null : on ? <ChevronDown {...ICON} /> : <ChevronRight {...ICON} />}</span>
          <Database {...ICON} />
          <span className="min-w-0 flex-1 truncate">{v.name}</span>
        </button>
        <span className={cn("shrink-0 rounded-full px-1.5 font-sans text-[10.5px]", v.mode === "rw" ? "bg-accent-weak text-accent" : "bg-surface-2 text-muted")} title={v.mode === "rw" ? "Attached read-write" : "Attached read-only"}>
          {v.mode}
          {v.latest != null ? ` · v${v.latest}` : ""}
        </span>
        <MoreButton label={`More for ${v.name}`} onOpen={setAnchor} />
      </div>
      {anchor && (
        <Popover anchor={anchor} onClose={() => setAnchor(null)} label={`${v.name} menu`} width={300} className="p-1.5">
          <MenuList label={`${v.name} menu`}>
            <MenuItem onSelect={() => (setAnchor(null), void copy(code, "path for code"))} hint={<code className="truncate text-[11px]">{code}</code>}>
              Copy path for code
            </MenuItem>
            {full && (
              <MenuItem disabled={Boolean(full.writer)} title={full.writer ? `Wait until ${full.writer} stops writing to it` : undefined} onSelect={() => (setAnchor(null), setAdding(true))}>
                Add files…
              </MenuItem>
            )}
            {desktop && (
              <MenuItem disabled={empty} onSelect={() => (setAnchor(null), void volumes.reveal(v.volume_id).catch((err: unknown) => toast(err instanceof Error ? err.message : "Couldn't open Finder.")))}>
                Show in Finder
              </MenuItem>
            )}
            <span className="block px-2 pt-1 text-[11.5px] text-muted">Modal notebooks don't get volumes.</span>
          </MenuList>
        </Popover>
      )}
      {on && <PaneDir pane={pane} source={{ kind: "vol", vid: v.volume_id }} place={place} dir="" depth={1} />}
      {adding && full && <AddFilesDrawer v={full} desktop={desktop} onClose={() => setAdding(false)} />}
      <span className="sr-only">{bytes(v.bytes)}</span>
    </div>
  );
}

const pointAnchor = (ev: MouseEvent): Anchor => ({ left: ev.clientX, top: ev.clientY, right: ev.clientX, bottom: ev.clientY });

function MoreButton({ label, onOpen }: { label: string; onOpen: (a: Anchor) => void }) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-haspopup="menu"
      className="inline-grid size-[22px] shrink-0 place-items-center rounded-[5px] text-muted opacity-0 hover:bg-surface hover:text-fg focus-visible:opacity-100 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
      onClick={(ev) => onOpen(anchorOf(ev.currentTarget))}
      data-testid="row-more"
    >
      <MoreHorizontal {...ICON} />
    </button>
  );
}

/** "From CPC audio encoder · src/model.py" (and "changed since fork"): a copied file's provenance (M17). */
export function sourceLine(src: NonNullable<TreeEntry["source"]>): string {
  return `From ${src.title}${src.deleted ? " (removed)" : ""} · ${src.path}${src.changed ? " · changed since fork" : ""}`;
}

/** The fork glyph and the changed dot after a copied file's name. */
export function SourceMarks({ src }: { src: NonNullable<TreeEntry["source"]> }) {
  return (
    <>
      <span className="inline-flex shrink-0 text-muted" title={sourceLine(src)} aria-label={sourceLine(src)} data-testid="fork-glyph">
        <GitFork size={12} strokeWidth={1.6} aria-hidden />
      </span>
      {src.changed && <span className="inline-block size-[6px] shrink-0 rounded-full bg-warn" aria-hidden data-testid="changed-dot" />}
    </>
  );
}

function PaneRow({ pane, entry, id, depth, place, src, vol }: { pane: PaneProps; entry: TreeEntry; id: string; depth: number; place: Place; src: Source; vol?: string }) {
  const [anchor, setAnchor] = useState<Anchor | null>(null);
  const [renaming, setRenaming] = useState(false);
  const copy = useCopy();
  const toast = useToast((s) => s.show);
  const navigate = useNavigate();
  const isDir = entry.kind === "dir";
  const on = pane.open.has(id);
  const p = pathsFor(place, entry);
  const from = entry.source;
  if (renaming)
    return (
      <div className="py-1 pr-1.5" style={{ paddingLeft: 8 + depth * 14 }}>
        <NameInput
          value={entry.name}
          label={`New name for ${entry.path}`}
          verb="rename"
          note={entry.kind === "notebook" ? ".ipynb is added" : undefined}
          onSave={(n) => pane.onRename(entry.path, n).then(() => setRenaming(false))}
          onCancel={() => setRenaming(false)}
        />
      </div>
    );
  return (
    <>
      <TreeRow
        entry={entry}
        depth={depth}
        open={on}
        selected={pane.current === id}
        muted={entry.read_only && pane.current !== id}
        className={cn(anchor && pane.current !== id && "bg-surface-2")}
        onClick={() => (isDir ? pane.onToggle(id) : pane.onOpen(entry.path, vol))}
        title={from ? `${entry.path}\n${sourceLine(from)}` : entry.path}
        after={from ? <SourceMarks src={from} /> : null}
        data={{ vol }}
        onContextMenu={(ev) => (ev.preventDefault(), setAnchor(pointAnchor(ev)))}
        trailing={
          <>
            {!isDir && entry.size != null && entry.size >= 1e6 && <span className="ml-auto shrink-0 font-sans text-[11px] text-muted">{bytes(entry.size)}</span>}
            <MoreButton label={`More for ${entry.name}`} onOpen={setAnchor} />
          </>
        }
      />
      {anchor && (
        <Popover anchor={anchor} onClose={() => setAnchor(null)} label={`${entry.name} menu`} width={320} className="p-1.5">
          <MenuList label={`${entry.name} menu`}>
            <MenuItem onSelect={() => (setAnchor(null), void copy(p.code, p.macOnly ? "full path (this Mac only)" : "path for code"))} hint={p.macOnly ? "this Mac only" : undefined}>
              <span className="flex min-w-0 flex-col leading-tight">
                Copy path for code
                <code className="truncate text-[11px] text-muted" data-testid="menu-code-path">
                  {p.code}
                </code>
              </span>
            </MenuItem>
            <MenuItem onSelect={() => (setAnchor(null), void copy(p.mac, "full path"))}>
              <span className="flex min-w-0 flex-col leading-tight">
                Copy full path on this Mac
                <code className="truncate text-[11px] text-muted">{p.mac}</code>
              </span>
            </MenuItem>
            {!isDir && <MenuItem onSelect={() => (setAnchor(null), pane.onOpen(entry.path, vol))}>Open</MenuItem>}
            {entry.renamable && (
              <MenuItem disabled={entry.kernel_live} title={entry.kernel_live ? "Stop its kernel first" : undefined} onSelect={() => (setAnchor(null), setRenaming(true))}>
                Rename
              </MenuItem>
            )}
            {from && (
              <MenuItem
                disabled={from.deleted || !from.available}
                onSelect={() => (setAnchor(null), void navigate({ to: "/journal/$expId/files", params: { expId: from.experiment_id }, search: { path: from.path } }))}
                hint={from.deleted ? "the source experiment was removed" : !from.available ? "not there any more" : undefined}
                title={from.deleted || !from.available ? undefined : `${from.title} · ${from.path}`}
              >
                Open the source
              </MenuItem>
            )}
            {pane.desktop && (
              <MenuItem onSelect={() => (setAnchor(null), void reveal(src, entry.path).catch((err: unknown) => toast(err instanceof Error ? err.message : "Couldn't open Finder.")))}>
                Show in Finder
              </MenuItem>
            )}
            {from && <span className="block px-2 pt-1 text-[11.5px] text-muted">{sourceLine(from)}.</span>}
            {p.note && <span className="block px-2 pt-1 text-[11.5px] text-muted">{p.note}.</span>}
            {p.macOnly && <span className="block px-2 pt-1 text-[11.5px] text-muted">Runs and remote kernels don't get this file in their copy of the folder.</span>}
          </MenuList>
        </Popover>
      )}
    </>
  );
}
