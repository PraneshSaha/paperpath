/** The experiment workspace's file pane (docs/phases/M9a.md §9.11), Colab-style: the experiment folder (the
 * working folder of its runs and kernels) and each attached volume's newest version, folders collapsed and
 * opened one at a time, a page of 200 entries with "Show more". Each row's ⋯ (or right-click) menu copies its
 * path for code or its full path, opens, renames, adds files to a volume, or shows it in Finder. */
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Database, File, FileCode2, FileImage, NotebookText, MoreHorizontal } from "lucide-react";
import { useState, type MouseEvent, type ReactNode } from "react";
import { bytes } from "../../lib/impl";
import type { Experiment } from "../../lib/journal";
import { cn } from "../../lib/utils";
import { volumes, type ExpVolume } from "../../lib/volumes";
import { pathsFor, rowId, workspace, type Listing, type Place, type TreeEntry, type VolListing } from "../../lib/workspace";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Label } from "../ui/card";
import { NameInput } from "../ui/inline-name";
import { MenuItem, MenuList } from "../ui/menu";
import { Popover, anchorOf, type Anchor } from "../ui/popover";
import { QueryState } from "../ui/state";
import { AddFilesDrawer } from "../volumes/AddFiles";
import { AttachVolumeMenu } from "../volumes/ExperimentVolumes";
import { reveal, useCopy, type Source } from "./FileView";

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

const ICON = { size: 14, strokeWidth: 1.6, "aria-hidden": true } as const;
const iconFor = (k: TreeEntry["kind"]) =>
  k === "notebook" ? <NotebookText {...ICON} /> : k === "image" ? <FileImage {...ICON} /> : k === "text" ? <FileCode2 {...ICON} /> : <File {...ICON} />;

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
        <Dir pane={p} source={{ kind: "exp", eid: p.e.id }} place={{ kind: "exp", root: p.e.folder }} dir="" depth={0} />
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

type Src = { kind: "exp"; eid: string } | { kind: "vol"; vid: string };

/** One folder's page of entries (and, under each open folder, its own). */
function Dir({ pane, source, place, dir, depth, offset = 0 }: { pane: PaneProps; source: Src; place: Place; dir: string; depth: number; offset?: number }) {
  const q = useQuery({
    queryKey: source.kind === "exp" ? ["ws-tree", source.eid, dir, offset] : ["ws-vol", source.vid, dir, offset],
    queryFn: (): Promise<Listing> => (source.kind === "exp" ? workspace.tree(source.eid, dir, offset) : workspace.volTree(source.vid, dir, offset)),
  });
  const [more, setMore] = useState(false);
  const vol = source.kind === "vol" ? source.vid : undefined;
  const vl = source.kind === "vol" ? (q.data as VolListing | undefined) : undefined;
  const volPlace: Place = vl ? { kind: "vol", root: vl.root, env_name: vl.env_name, name: vl.name } : place;
  const src: Source = source.kind === "exp" ? source : { kind: "vol", vid: source.vid, n: vl?.n ?? 0, name: vl?.name ?? "" };
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {q.data?.entries.map((x) => {
        const id = rowId(vol, x.path);
        return (
          <div key={x.path} role="none">
            <Row pane={pane} entry={x} id={id} depth={depth} place={volPlace} src={src} vol={vol} />
            {x.kind === "dir" && pane.open.has(id) && <Dir pane={pane} source={source} place={volPlace} dir={x.path} depth={depth + 1} />}
          </div>
        );
      })}
      {q.data && q.data.entries.length === 0 && offset === 0 && <span className="block py-1 text-[12px] text-muted" style={{ paddingLeft: 30 + depth * 14 }}>Empty</span>}
      {q.data && q.data.more > 0 &&
        (more ? (
          <Dir pane={pane} source={source} place={place} dir={dir} depth={depth} offset={offset + q.data.entries.length} />
        ) : (
          <button type="button" className="block py-1 text-left text-[12px] text-accent hover:underline" style={{ paddingLeft: 30 + depth * 14 }} onClick={() => setMore(true)} data-testid="pane-more">
            Show {Math.min(q.data.more, 200)} more ({q.data.more} left)
          </button>
        ))}
    </QueryState>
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
      {on && <Dir pane={pane} source={{ kind: "vol", vid: v.volume_id }} place={place} dir="" depth={1} />}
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

function Row({ pane, entry, id, depth, place, src, vol }: { pane: PaneProps; entry: TreeEntry; id: string; depth: number; place: Place; src: Source; vol?: string }) {
  const [anchor, setAnchor] = useState<Anchor | null>(null);
  const [renaming, setRenaming] = useState(false);
  const copy = useCopy();
  const toast = useToast((s) => s.show);
  const isDir = entry.kind === "dir";
  const on = pane.open.has(id);
  const p = pathsFor(place, entry);
  const pad = { paddingLeft: 8 + depth * 14 };
  if (renaming)
    return (
      <div className="py-1 pr-1.5" style={pad}>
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
  const click = () => (isDir ? pane.onToggle(id) : pane.onOpen(entry.path, vol));
  return (
    <>
      <div
        className={cn(
          "group flex h-[28px] items-center gap-1 pr-1 font-mono text-[12.5px]",
          pane.current === id ? "bg-accent-weak text-accent" : "hover:bg-surface-2",
          anchor && pane.current !== id && "bg-surface-2",
        )}
        style={pad}
        role="treeitem"
        aria-selected={pane.current === id}
        aria-expanded={isDir ? on : undefined}
        data-testid="file-row"
        data-path={entry.path}
        data-vol={vol}
        onContextMenu={(ev) => (ev.preventDefault(), setAnchor(pointAnchor(ev)))}
      >
        <button type="button" className="flex min-w-0 flex-1 items-center gap-1 text-left" onClick={click} title={entry.path}>
          <span className="w-4 shrink-0 text-muted">{isDir ? on ? <ChevronDown {...ICON} /> : <ChevronRight {...ICON} /> : null}</span>
          {!isDir && <span className="shrink-0 text-muted">{iconFor(entry.kind)}</span>}
          <span className={cn("min-w-0 flex-1 truncate", entry.read_only && pane.current !== id && "text-muted")}>
            {entry.name}
            {isDir ? "/" : ""}
          </span>
        </button>
        {!isDir && entry.size != null && entry.size >= 1e6 && <span className="shrink-0 font-sans text-[11px] text-muted">{bytes(entry.size)}</span>}
        <MoreButton label={`More for ${entry.name}`} onOpen={setAnchor} />
      </div>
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
            {pane.desktop && (
              <MenuItem onSelect={() => (setAnchor(null), void reveal(src, entry.path).catch((err: unknown) => toast(err instanceof Error ? err.message : "Couldn't open Finder.")))}>
                Show in Finder
              </MenuItem>
            )}
            {p.note && <span className="block px-2 pt-1 text-[11.5px] text-muted">{p.note}.</span>}
            {p.macOnly && <span className="block px-2 pt-1 text-[11.5px] text-muted">Runs and remote kernels don't get this file in their copy of the folder.</span>}
          </MenuList>
        </Popover>
      )}
    </>
  );
}
