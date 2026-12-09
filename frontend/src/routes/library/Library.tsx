import { Link, useNavigate } from "@tanstack/react-router";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileUp, FolderOpen, FolderSync, Plus, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useToast } from "../../components/toast";
import { EmptyState, Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Dropzone } from "../../components/ui/dropzone";
import { ErrorText } from "../../components/ui/field";
import { Menu, MenuItem } from "../../components/ui/menu";
import { Page } from "../../components/ui/page";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { lib, type ImportOut, type LibraryPage } from "../../lib/library";
import { useSSE } from "../../lib/sse";
import { ArxivDrawer } from "./ArxivDrawer";
import { PaperDrawer } from "./PaperDrawer";
import { PaperRow } from "./PaperRow";

type StatusFilter = "all" | "unread" | "reading" | "finished" | "attention";
type SortKey = "added" | "year" | "title" | "opened";

/** Refetch the library when the server says something changed (debounced: a parse emits several events). */
export function useLibraryLive(): void {
  const qc = useQueryClient();
  const t = useRef<ReturnType<typeof setTimeout> | null>(null);
  useSSE(
    () => {
      if (t.current) clearTimeout(t.current);
      t.current = setTimeout(() => void qc.invalidateQueries({ queryKey: ["library"] }), 250);
    },
    ["library.changed", "job.progress", "job.status"],
  );
}

export function importSummary(out: ImportOut): string {
  const added = out.imported.filter((i) => !i.duplicate).length;
  const dup = out.imported.length - added;
  const parts = [added ? `Added ${added} paper${added === 1 ? "" : "s"}` : "Nothing new added"];
  if (dup) parts.push(`${dup} already in your library`);
  if (out.errors.length) parts.push(`${out.errors.length} skipped`);
  return parts.join(" · ");
}

export function Library() {
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [sort, setSort] = useState<SortKey>("added");
  const [openId, setOpenId] = useState<number | null>(null);
  const [arxivOpen, setArxivOpen] = useState(false);
  const [importErrors, setImportErrors] = useState<ImportOut["errors"]>([]);
  const files = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const toast = useToast((s) => s.show);
  const qc = useQueryClient();
  const navigate = useNavigate();
  useLibraryLive();

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);

  const list = useQuery({
    queryKey: ["library", debounced, status, sort],
    queryFn: () => lib.list({ q: debounced, status, sort }),
    placeholderData: keepPreviousData,
  });

  const upload = useMutation({
    mutationFn: (f: File[]) => lib.upload(f),
    onSuccess: (out) => {
      toast(importSummary(out));
      setImportErrors(out.errors);
      void qc.invalidateQueries({ queryKey: ["library"] });
    },
  });

  const pickFiles = (fl: FileList | null) => {
    const pdfs = [...(fl ?? [])].filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (pdfs.length) upload.mutate(pdfs);
    else if (fl?.length) toast("No PDFs in that selection");
  };

  const counts = list.data?.counts;
  const options = useMemo(
    () =>
      (
        [
          ["all", "All"],
          ["unread", "Unread"],
          ["reading", "Reading"],
          ["finished", "Finished"],
          ["attention", "Needs attention"],
        ] as const
      ).map(([value, label]) => ({
        value,
        label: (
          <>
            {label}
            {counts && <span className="text-[11px] opacity-75">{value === "attention" ? counts.attention + counts.metadata : counts[value]}</span>}
          </>
        ),
      })),
    [counts],
  );

  // counts follow the search, so "empty" means no papers at all: only when nothing is being searched
  const empty = !debounced && list.data?.counts.all === 0;

  return (
    <Dropzone onFiles={(f) => upload.mutate(f)}>
      <Page
        title="Library"
        subtitle="Every paper you've added. Files you import are copied here; watched folders are read in place and never changed."
      >
        <Toolbar>
          <div className="relative min-w-[220px] flex-1">
            <Search size={15} strokeWidth={1.6} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" />
            <input
              aria-label="Search your library"
              placeholder="Search titles and abstracts"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              className="w-full pl-8"
            />
          </div>
          <select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            <option value="added">Recently added</option>
            <option value="opened">Recently read</option>
            <option value="year">Newest first</option>
            <option value="title">Title A–Z</option>
          </select>
          <Menu
            label="Add papers"
            buttonProps={{ variant: "primary" }}
            trigger={
              <>
                <Plus size={15} strokeWidth={1.8} /> Add papers
              </>
            }
          >
            {(close) => (
              <>
                <MenuItem
                  icon={<Search size={15} strokeWidth={1.6} />}
                  onSelect={() => {
                    close();
                    setArxivOpen(true);
                  }}
                >
                  Search arXiv
                </MenuItem>
                <MenuItem
                  icon={<FileUp size={15} strokeWidth={1.6} />}
                  onSelect={() => {
                    close();
                    files.current?.click();
                  }}
                >
                  Import PDF files…
                </MenuItem>
                <MenuItem
                  icon={<FolderOpen size={15} strokeWidth={1.6} />}
                  onSelect={() => {
                    close();
                    folder.current?.click();
                  }}
                >
                  Import a folder…
                </MenuItem>
                <MenuItem
                  icon={<FolderSync size={15} strokeWidth={1.6} />}
                  onSelect={() => {
                    close();
                    void navigate({ to: "/preferences/library" });
                  }}
                >
                  Watch a folder…
                </MenuItem>
              </>
            )}
          </Menu>
          <input ref={files} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(e) => (pickFiles(e.target.files), (e.target.value = ""))} />
          <input
            ref={folder}
            type="file"
            multiple
            hidden
            // a folder picker: the browser uploads every file in it; we keep the PDFs
            {...({ webkitdirectory: "" } as Record<string, string>)}
            onChange={(e) => (pickFiles(e.target.files), (e.target.value = ""))}
          />
        </Toolbar>

        {!empty && <Segmented label="Filter by status" value={status} onChange={setStatus} options={options} />}

        {upload.isPending && <p className="text-muted">Uploading…</p>}
        <ErrorText error={upload.error} />
        {importErrors.length > 0 && (
          <div role="alert" className="text-[13px] text-bad">
            {importErrors.map((e) => (
              <div key={e.name}>
                {e.name}: {e.error}
              </div>
            ))}
          </div>
        )}

        <QueryState pending={list.isPending} error={list.error}>
          {empty ? (
            <EmptyState
              title="Your library is empty"
              actions={
                <>
                  <Button variant="primary" onClick={() => setArxivOpen(true)}>
                    <Search size={15} strokeWidth={1.6} /> Search arXiv
                  </Button>
                  <Button onClick={() => files.current?.click()}>
                    <FileUp size={15} strokeWidth={1.6} /> Import PDFs
                  </Button>
                  <Button variant="ghost" asChild>
                    <Link to="/preferences/library">
                      <FolderSync size={15} strokeWidth={1.6} /> Watch a folder
                    </Link>
                  </Button>
                </>
              }
            >
              Add papers from arXiv, import PDFs (or drop them anywhere on this page), or point PaperPath at a folder you already keep papers
              in.
            </EmptyState>
          ) : (
            <Results data={list.data} onOpenDetails={setOpenId} filtered={Boolean(debounced) || status !== "all"} />
          )}
        </QueryState>
      </Page>
      <PaperDrawer paperId={openId} onClose={() => setOpenId(null)} />
      <ArxivDrawer open={arxivOpen} onOpenChange={setArxivOpen} />
    </Dropzone>
  );
}

function Results({ data, onOpenDetails, filtered }: { data: LibraryPage | undefined; onOpenDetails: (id: number) => void; filtered: boolean }) {
  if (!data) return null;
  if (!data.items.length) return <p className="text-muted">{filtered ? "No papers match." : "Nothing here yet."}</p>;
  return (
    <ul aria-label="Papers" className="flex flex-col gap-2">
      {data.items.map((p) => (
        <li key={p.id}>
          <PaperRow paper={p} onDetails={() => onOpenDetails(p.id)} />
        </li>
      ))}
      {data.total > data.items.length && <li className="text-[13px] text-muted">Showing the first {data.items.length} of {data.total}. Search to narrow it down.</li>}
    </ul>
  );
}
