/** Research (docs/phases/M11.md §11.5): one page for your questions, the experiments testing them and what you
 * found. Board: questions and ideas by where they stand. Journal: notes, runs, notebook sessions and findings
 * by day, beside your experiments (docs/phases/M9a.md §9.2). Discussions: your agent discussions (M10). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { DiscussDrawer } from "../../components/discussion/DiscussDrawer";
import { DiscussionList } from "../../components/discussion/DiscussionList";
import { Composer, EntryItem } from "../../components/journal/Entry";
import { StartExperimentDrawer } from "../../components/journal/StartExperiment";
import { ExperimentGraph, ExperimentGraphCard, type Scope } from "../../components/journal/ExperimentGraph";
import { STATUS_TONE } from "../../components/journal/status";
import { Board } from "../../components/research/Board";
import { EmptyState, Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card, CardHeader, Label } from "../../components/ui/card";
import { Page } from "../../components/ui/page";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { byDay, dayLabel, journal, type Lineage } from "../../lib/journal";
import { families, family } from "../../lib/lineage";
import { bank } from "../../lib/passes";
import { useSSE } from "../../lib/sse";

export type ResearchView = "board" | "journal" | "discussions";
type Show = "all" | "note" | "run" | "finding";
const VIEWS: { id: ResearchView; label: string }[] = [
  { id: "board", label: "Board" },
  { id: "journal", label: "Journal" },
  { id: "discussions", label: "Discussions" },
];
const lastEntry = (d: string) => (d === "Today" || d === "Yesterday" ? d.toLowerCase() : d);

export function ResearchPage() {
  const search = useSearch({ from: "/research" });
  const view = search.view ?? "board";
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [paperId, setPaperId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [starting, setStarting] = useState(false);
  const [discussing, setDiscussing] = useState(false);
  const [lookingBack, setLookingBack] = useState(false);
  useSSE(() => void qc.invalidateQueries({ queryKey: ["journal"] }), ["journal.changed", "impl.changed"]);
  // the shared paper filter: papers your questions are about
  const all = useQuery({ queryKey: ["bank", "board-papers"], queryFn: () => bank.list() });
  const papers = [...new Map((all.data?.items ?? []).flatMap((i) => i.papers).map((p) => [p.id, p])).values()].sort((a, b) => a.title.localeCompare(b.title));
  // rebuilt from known keys: switching view drops the question and the graph's focus (graph, scope)
  const go = (v: ResearchView) => void navigate({ to: "/research", search: v === "board" ? {} : { view: v } });
  return (
    <Page
      title="Research"
      subtitle="Your questions and ideas, the experiments testing them, and what you found."
      badges={
        <span className="ml-auto flex flex-wrap gap-2">
          {view === "board" && (
            <Button variant="primary" onClick={() => setCreating(true)} data-testid="new-item">
              New question
            </Button>
          )}
          {view === "journal" && (
            <>
              <Button onClick={() => setDiscussing(true)} data-testid="discuss-entries">
                Discuss these entries…
              </Button>
              <Button onClick={() => setLookingBack(true)} data-testid="look-back">
                Look back…
              </Button>
              <Button variant="primary" onClick={() => setStarting(true)} data-testid="new-experiment">
                New experiment
              </Button>
            </>
          )}
        </span>
      }
    >
      <div className="flex flex-wrap items-end justify-between gap-2 border-b border-line">
        <nav className="tabs !border-b-0" aria-label="Research">
          {VIEWS.map((v) => (
            <button key={v.id} type="button" className={view === v.id ? "on" : undefined} aria-current={view === v.id ? "page" : undefined} onClick={() => go(v.id)} data-testid={`view-${v.id}`}>
              {v.label}
            </button>
          ))}
        </nav>
        {view !== "discussions" && papers.length > 0 && (
          <select aria-label="Paper" value={paperId ?? ""} onChange={(e) => setPaperId(e.target.value ? Number(e.target.value) : null)} className="mb-1.5 !w-auto max-w-[260px]">
            <option value="">All papers</option>
            {papers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title.split(":")[0]}
              </option>
            ))}
          </select>
        )}
      </div>
      {view === "board" && (
        <Board
          paperId={paperId}
          creating={creating}
          onCreated={() => setCreating(false)}
          openItem={search.answers ? null : (search.item ?? null)}
          onOpenItem={(id) => void navigate({ to: "/research", search: id ? { item: id } : {} })}
          answersFor={search.answers ? (search.item ?? null) : null}
          onAnswers={(id) => void navigate({ to: "/research", search: id ? { item: id, answers: 1 } : {} })}
        />
      )}
      {view === "journal" && <JournalView paperId={paperId} graph={search.graph ?? null} scope={search.scope === "line" ? "line" : "family"} />}
      {view === "discussions" && (
        <Card className="min-w-0">
          <DiscussionList empty="No discussions yet. Start one from the Journal (“Discuss these entries…”), an experiment or a question." />
        </Card>
      )}
      <StartExperimentDrawer open={starting} onClose={() => setStarting(false)} />
      <DiscussDrawer open={discussing} onClose={() => setDiscussing(false)} kind="journal" />
      <DiscussDrawer open={lookingBack} onClose={() => setLookingBack(false)} kind="journal" lookBack />
    </Page>
  );
}

/** The journal: the timeline beside your experiments (unchanged from M9a, with findings in it). */
function JournalView({ paperId, graph, scope }: { paperId: number | null; graph: string | null; scope: Scope }) {
  const [show, setShow] = useState<Show>("all");
  const [exp, setExp] = useState("");
  const exps = useQuery({ queryKey: ["journal", "experiments"], queryFn: journal.experiments });
  const ents = useQuery({
    queryKey: ["journal", "entries", show, exp, paperId],
    queryFn: () => journal.entries({ kind: show === "all" ? undefined : show, experiment_id: exp || undefined, paper_id: paperId ?? undefined }),
  });
  const list = exps.data?.experiments ?? [];
  const groups = byDay(ents.data?.entries ?? []);
  const titles = new Map([...(exps.data?.lineage.nodes ?? []).map((n) => [n.id, n.title] as const), ...list.map((x) => [x.id, x.title] as const)]);
  return (
    <div className="flex flex-col gap-4">
    {exps.data && <ResearchGraph lineage={exps.data.lineage} graph={graph} scope={scope} />}
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
      <Card className="min-w-0 gap-4" data-testid="journal-timeline">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented
            label="Show"
            value={show}
            onChange={setShow}
            options={[
              { value: "all", label: "All" },
              { value: "note", label: "Notes" },
              { value: "run", label: "Runs" },
              { value: "finding", label: "Findings" },
            ]}
          />
          <select aria-label="Experiment" value={exp} onChange={(e) => setExp(e.target.value)} className="!w-auto max-w-[260px]">
            <option value="">All experiments</option>
            {list.map((x) => (
              <option key={x.id} value={x.id}>
                {x.title}
              </option>
            ))}
          </select>
        </div>
        <Composer placeholder="A thought that isn't tied to one experiment…" />
        <QueryState pending={ents.isPending} error={ents.error}>
          {groups.length ? (
            <div className="flex flex-col gap-3.5">
              {groups.map((g) => (
                <section key={g.day} className="flex flex-col gap-3.5" aria-label={g.day}>
                  <h3 className="label">{g.day}</h3>
                  {g.items.map((e) => (
                    <EntryItem key={e.id} e={e} />
                  ))}
                </section>
              ))}
            </div>
          ) : (
            <p className="m-0 text-[13px] text-muted">{show === "all" && !exp && paperId === null ? "Nothing yet. Write a note, or start an experiment: its runs land here." : "Nothing matches."}</p>
          )}
        </QueryState>
      </Card>
      <section className="flex flex-col gap-2.5" aria-label="Experiments">
        <h2>Experiments</h2>
        <QueryState pending={exps.isPending} error={exps.error}>
          {list.length ? (
            list.map((x) => (
              <Link key={x.id} to="/journal/$expId" params={{ expId: x.id }} className="card flex flex-col gap-1 !p-3 no-underline hover:border-accent" data-testid="experiment-card">
                <span className="flex items-start justify-between gap-2">
                  <b className="text-[13.5px]">{x.title}</b>
                  <Pill tone={STATUS_TONE[x.status]}>{x.status}</Pill>
                </span>
                <span className="text-xs text-muted">
                  {x.parents.length ? `fork of ${titles.get(x.parents[0]) ?? "an experiment"}${x.parents.length > 1 ? ` + ${x.parents.length - 1}` : ""} · ` : ""}
                  {x.papers.length ? `${x.papers.length} paper${x.papers.length === 1 ? "" : "s"} · ` : ""}
                  {x.last_entry_at ? `last entry ${lastEntry(dayLabel(x.last_entry_at))}` : "no entries yet"}
                </span>
              </Link>
            ))
          ) : (
            <EmptyState title="No experiments yet">
              Start one here, or tick questions on the{" "}
              <Link to="/research" className="text-accent hover:underline">
                Board
              </Link>{" "}
              and test them.
            </EmptyState>
          )}
        </QueryState>
      </section>
    </div>
    </div>
  );
}

/** The experiment graph on Research → Journal (M17 §17.1.8): family by family, or one family when `graph`
 * names an experiment in it (the focus lives in the route, so Back returns to all families). */
function ResearchGraph({ lineage, graph, scope }: { lineage: Lineage; graph: string | null; scope: Scope }) {
  const navigate = useNavigate();
  const [missing, setMissing] = useState(false);
  const known = graph !== null && lineage.nodes.some((n) => n.id === graph);
  useEffect(() => {
    if (graph !== null && !known) {
      setMissing(true);
      void navigate({ to: "/research", search: { view: "journal" }, replace: true });
    }
  }, [graph, known, navigate]);
  const open = (id: string) => void navigate({ to: "/journal/$expId", params: { expId: id } });
  const focus = (id: string, s?: Scope) => (setMissing(false), void navigate({ to: "/research", search: { view: "journal", graph: id, ...(s === "line" ? { scope: "line" as const } : {}) } }));
  if (!lineage.nodes.length) return missing ? <p className="m-0 text-[12.5px] text-muted">That experiment isn't in the graph.</p> : null;
  if (graph && known) {
    const title = lineage.nodes.find((n) => n.id === graph)?.title ?? "";
    return (
      <ExperimentGraphCard
        lineage={lineage}
        here={graph}
        title={`Graph of ${title}`}
        scope={scope}
        onScope={(s) => focus(graph, s)}
        onOpen={open}
        action={() => (
          <Button size="sm" variant="ghost" onClick={() => void navigate({ to: "/research", search: { view: "journal" } })} data-testid="show-all-families">
            Show all families
          </Button>
        )}
      />
    );
  }
  const fams = families(lineage);
  return (
    <Card className="min-w-0" data-testid="experiment-graph">
      <CardHeader title={<h2>Experiment graph</h2>} badges={<span className="text-[12px] text-muted">{fams.length} famil{fams.length === 1 ? "y" : "ies"} · click one to open it, or pick a family</span>} />
      {missing && (
        <p className="m-0 text-[12.5px] text-muted" data-testid="graph-missing">
          That experiment isn't in the graph.
        </p>
      )}
      {fams.map((f) => (
        <section key={f.root.id} className="flex flex-col gap-2 border-t border-line pt-2" aria-label={`Family of ${f.root.title}`} data-testid="graph-family">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Label>
              {f.root.title} · {f.size}
            </Label>
            <Button size="sm" variant="ghost" onClick={() => focus(f.root.id)} data-testid="show-family">
              Show only this family
            </Button>
          </div>
          <ExperimentGraph lineage={lineage} ids={family(lineage, f.root.id)} onOpen={open} />
        </section>
      ))}
      <span className="text-[12px] text-muted">Only experiments with a parent or a fork are drawn; a removed parent stays as a dashed node while its forks live.</span>
    </Card>
  );
}
