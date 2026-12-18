/** The research journal (docs/phases/M9a.md §9.2): notes and finished runs across experiments and papers,
 * grouped by day, with your experiments beside them. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { Composer, EntryItem } from "../../components/journal/Entry";
import { StartExperimentDrawer } from "../../components/journal/StartExperiment";
import { EmptyState, Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card } from "../../components/ui/card";
import { Page } from "../../components/ui/page";
import { Pill, type Tone } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { byDay, dayLabel, journal, type ExperimentStatus } from "../../lib/journal";
import { useSSE } from "../../lib/sse";

export const STATUS_TONE: Record<ExperimentStatus, Tone> = { planned: "neutral", running: "acc", done: "good", dropped: "warn" };
type Show = "all" | "note" | "run";
const lastEntry = (d: string) => (d === "Today" || d === "Yesterday" ? d.toLowerCase() : d);

export function JournalPage() {
  const qc = useQueryClient();
  const [show, setShow] = useState<Show>("all");
  const [exp, setExp] = useState("");
  const [starting, setStarting] = useState(false);
  const exps = useQuery({ queryKey: ["journal", "experiments"], queryFn: journal.experiments });
  const ents = useQuery({
    queryKey: ["journal", "entries", show, exp],
    queryFn: () => journal.entries({ kind: show === "all" ? undefined : show, experiment_id: exp || undefined }),
  });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["journal"] }), ["journal.changed", "impl.changed"]);
  const list = exps.data?.experiments ?? [];
  const groups = byDay(ents.data?.entries ?? []);
  return (
    <Page
      title="Journal"
      subtitle="Your experiments and notes, across papers and paths."
      badges={
        <span className="ml-auto">
          <Button variant="primary" onClick={() => setStarting(true)} data-testid="new-experiment">
            New experiment
          </Button>
        </span>
      }
    >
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
              <p className="m-0 text-[13px] text-muted">{show === "all" && !exp ? "Nothing yet. Write a note, or start an experiment: its runs land here." : "Nothing matches."}</p>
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
                    {x.papers.length ? `${x.papers.length} paper${x.papers.length === 1 ? "" : "s"} · ` : ""}
                    {x.last_entry_at ? `last entry ${lastEntry(dayLabel(x.last_entry_at))}` : "no entries yet"}
                  </span>
                </Link>
              ))
            ) : (
              <EmptyState title="No experiments yet">
                Start one here, or from an experiment idea in <Link to="/questions" className="text-accent hover:underline">Questions</Link>.
              </EmptyState>
            )}
          </QueryState>
        </section>
      </div>
      <StartExperimentDrawer open={starting} onClose={() => setStarting(false)} />
    </Page>
  );
}
