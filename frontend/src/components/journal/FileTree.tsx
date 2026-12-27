/** One file tree (docs/phases/M17.md §17.1.2): a folder paged through `workspace.tree` / `volTree` (200 entries,
 * "Show more"), open folders listing their own below, and the 28px mono row layout. The workspace's file pane
 * draws its rows with ⋯ menus; the fork drawer draws them with checkboxes. Same query keys, same rows. */
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, File, FileCode2, FileImage, NotebookText } from "lucide-react";
import { useState, type MouseEvent, type ReactNode } from "react";
import { cn } from "../../lib/utils";
import { workspace, type Listing, type TreeEntry } from "../../lib/workspace";
import { QueryState } from "../ui/state";

export const ICON = { size: 14, strokeWidth: 1.6, "aria-hidden": true } as const;
export const iconFor = (k: TreeEntry["kind"]) =>
  k === "notebook" ? <NotebookText {...ICON} /> : k === "image" ? <FileImage {...ICON} /> : k === "text" ? <FileCode2 {...ICON} /> : <File {...ICON} />;

export type TreeSource = { kind: "exp"; eid: string } | { kind: "vol"; vid: string };

/** One folder's page of entries; under each open folder, its own (`isOpen`). `renderRow` draws each entry. */
export function TreeDir({
  source,
  dir,
  depth,
  offset = 0,
  isOpen,
  renderRow,
}: {
  source: TreeSource;
  dir: string;
  depth: number;
  offset?: number;
  isOpen: (entry: TreeEntry) => boolean;
  renderRow: (entry: TreeEntry, depth: number, listing: Listing) => ReactNode;
}) {
  const q = useQuery({
    queryKey: source.kind === "exp" ? ["ws-tree", source.eid, dir, offset] : ["ws-vol", source.vid, dir, offset],
    queryFn: (): Promise<Listing> => (source.kind === "exp" ? workspace.tree(source.eid, dir, offset) : workspace.volTree(source.vid, dir, offset)),
  });
  const [more, setMore] = useState(false);
  const pad = { paddingLeft: 30 + depth * 14 };
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {q.data?.entries.map((x) => (
        <div key={x.path} role="none">
          {renderRow(x, depth, q.data!)}
          {x.kind === "dir" && isOpen(x) && <TreeDir source={source} dir={x.path} depth={depth + 1} isOpen={isOpen} renderRow={renderRow} />}
        </div>
      ))}
      {q.data && q.data.entries.length === 0 && offset === 0 && (
        <span className="block py-1 text-[12px] text-muted" style={pad}>
          Empty
        </span>
      )}
      {q.data &&
        q.data.more > 0 &&
        (more ? (
          <TreeDir source={source} dir={dir} depth={depth} offset={offset + q.data.entries.length} isOpen={isOpen} renderRow={renderRow} />
        ) : (
          <button type="button" className="block py-1 text-left text-[12px] text-accent hover:underline" style={pad} onClick={() => setMore(true)} data-testid="pane-more">
            Show {Math.min(q.data.more, 200)} more ({q.data.more} left)
          </button>
        ))}
    </QueryState>
  );
}

/** A tree row's layout: indent, chevron (folders), an optional lead (a checkbox), icon, name, extras after the
 * name (the fork glyph, the changed dot) and a trailing slot (size, ⋯). */
export function TreeRow({
  entry,
  depth,
  open,
  selected,
  muted,
  onToggle,
  onClick,
  lead,
  after,
  trailing,
  title,
  onContextMenu,
  className,
  testId = "file-row",
  data,
}: {
  entry: TreeEntry;
  depth: number;
  open?: boolean;
  selected?: boolean;
  muted?: boolean;
  onToggle?: () => void;
  /** the name's button (a file opens; a folder toggles) */
  onClick?: () => void;
  lead?: ReactNode;
  after?: ReactNode;
  trailing?: ReactNode;
  title?: string;
  onContextMenu?: (ev: MouseEvent) => void;
  className?: string;
  testId?: string;
  data?: Record<string, string | undefined>;
}) {
  const isDir = entry.kind === "dir";
  const chevron = <span className="w-4 shrink-0 text-muted">{isDir ? open ? <ChevronDown {...ICON} /> : <ChevronRight {...ICON} /> : null}</span>;
  const name = (
    <>
      {!isDir && <span className="shrink-0 text-muted">{iconFor(entry.kind)}</span>}
      <span className={cn("min-w-0 truncate", muted && "text-muted")}>
        {entry.name}
        {isDir ? "/" : ""}
      </span>
      {after}
    </>
  );
  return (
    <div
      className={cn("group flex h-[28px] items-center gap-1 pr-1 font-mono text-[12.5px]", selected ? "bg-accent-weak text-accent" : "hover:bg-surface-2", className)}
      style={{ paddingLeft: 8 + depth * 14 }}
      role="treeitem"
      aria-selected={selected ?? false}
      aria-expanded={isDir ? Boolean(open) : undefined}
      data-testid={testId}
      data-path={entry.path}
      {...Object.fromEntries(Object.entries(data ?? {}).map(([k, v]) => [`data-${k}`, v]))}
      onContextMenu={onContextMenu}
    >
      {lead ? (
        <>
          {isDir ? (
            <button type="button" className="shrink-0" onClick={onToggle} aria-label={`${open ? "Close" : "Open"} ${entry.name}`}>
              {chevron}
            </button>
          ) : (
            chevron
          )}
          <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5" title={title ?? entry.path}>
            {lead}
            {name}
          </label>
        </>
      ) : (
        <button type="button" className="flex min-w-0 flex-1 items-center gap-1 text-left" onClick={onClick ?? onToggle} title={title ?? entry.path}>
          {chevron}
          {name}
        </button>
      )}
      {trailing}
    </div>
  );
}
