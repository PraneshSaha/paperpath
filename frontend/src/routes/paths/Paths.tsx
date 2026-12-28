import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Plus } from "lucide-react";
import { useState } from "react";
import { MiniSpine } from "../../components/path/bits";
import { useToast } from "../../components/toast";
import { EmptyState, Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { Page } from "../../components/ui/page";
import { Pill, type Tone } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { paths, statusLabel, usePathList, type PathFilter, type PathItem } from "../../lib/paths";

const TONE: Record<string, Tone> = { active: "acc", draft: "warn", building: "neutral", queued: "neutral", failed: "bad" };

function when(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

function PathCard({ p }: { p: PathItem }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [confirm, setConfirm] = useState(false);
  const done = () => void qc.invalidateQueries({ queryKey: ["paths"] });
  const archive = useMutation({ mutationFn: () => paths.patch(p.id, { archived: !p.archived }), onSuccess: () => (done(), toast(p.archived ? "Path restored" : "Path archived")) });
  const del = useMutation({ mutationFn: () => paths.delete(p.id), onSuccess: () => (done(), toast("Path deleted")) });
  const busy = p.status === "building" || p.status === "queued";
  return (
    <Card data-path={p.id}>
      <CardHeader
        title={
          <Link to="/paths/$pathId" params={{ pathId: p.id }} className="font-paper text-[17px] font-semibold text-fg no-underline hover:underline">
            {p.title}
          </Link>
        }
        badges={<Pill tone={p.archived ? "neutral" : (TONE[p.status] ?? "neutral")}>{statusLabel(p.status, p.archived)}</Pill>}
        actions={<span className="text-[13px] tabular-nums text-muted">{p.total ? `${p.done} / ${p.total}` : ""}</span>}
      />
      <div className="text-xs text-muted">
        {p.built_from.charAt(0).toUpperCase() + p.built_from.slice(1)} · started {when(p.created_at)} · {p.stages ? `${p.stages} stages · ` : ""}
        {p.source === "openalex" ? "OpenAlex" : p.source === "s2" ? "Semantic Scholar" : ""}
      </div>
      {p.spine.length > 0 && <MiniSpine spine={p.spine} label={`${p.spine.length} papers on the spine`} />}
      {confirm ? (
        <Toolbar>
          <Button variant="danger" size="sm" onClick={() => del.mutate()} disabled={del.isPending}>
            Delete
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setConfirm(false)}>
            Keep
          </Button>
          <span className="text-xs text-muted">Deletes the path and its build. Papers stay in your library.</span>
        </Toolbar>
      ) : (
        <Toolbar>
          <Button asChild variant={p.status === "active" ? "primary" : "default"} size="sm">
            <Link to="/paths/$pathId" params={{ pathId: p.id }}>
              {p.status === "draft" ? "Review draft" : busy ? "Watch the build" : "Open path"}
            </Link>
          </Button>
          <Button variant="ghost" size="sm" onClick={() => archive.mutate()} disabled={archive.isPending || busy}>
            {p.archived ? "Restore" : "Archive"}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setConfirm(true)} disabled={busy}>
            Delete
          </Button>
        </Toolbar>
      )}
      <ErrorText error={archive.error ?? del.error} />
    </Card>
  );
}

export function Paths() {
  const [filter, setFilter] = useState<PathFilter>("all");
  const q = usePathList(filter);
  const c = q.data?.counts;
  return (
    <Page
      title="Paths"
      subtitle={c ? `${c.active} active · ${c.draft} draft · ${c.archived} archived` : undefined}
      badges={
        <Button asChild variant="primary" size="sm" className="ml-auto">
          <Link to="/paths/new">
            <Plus size={14} /> New path
          </Link>
        </Button>
      }
    >
      <Segmented
        label="Filter paths"
        value={filter}
        onChange={setFilter}
        options={[
          { value: "all", label: `All${c ? ` · ${c.all}` : ""}` },
          { value: "active", label: `Active${c ? ` · ${c.active}` : ""}` },
          { value: "draft", label: `Draft${c ? ` · ${c.draft}` : ""}` },
          { value: "archived", label: `Archived${c ? ` · ${c.archived}` : ""}` },
        ]}
      />
      <QueryState pending={q.isPending} error={q.error}>
        {q.data && q.data.items.length === 0 ? (
          filter === "all" ? (
            <EmptyState
              title="No paths yet"
              actions={
                <Button asChild variant="primary">
                  <Link to="/paths/new">Build your first path</Link>
                </Button>
              }
            >
              A path is an ordered reading list through the papers on a topic: foundations first, then the ideas that build on them, up to the
              latest work. Start from a topic, a few papers you have, or a folder of PDFs.
            </EmptyState>
          ) : (
            <p className="text-muted">Nothing here.</p>
          )
        ) : (
          <div className="flex flex-col gap-3">{q.data?.items.map((p) => <PathCard key={p.id} p={p} />)}</div>
        )}
      </QueryState>
    </Page>
  );
}
