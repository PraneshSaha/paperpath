/** A primary paper's passes, wide (docs/phases/M7.md §7.2): pass 2's dimensions (editable, per path) and the
 * one-page critique side by side. The same parts as the reader's Passes tab. */
import { useMutation } from "@tanstack/react-query";
import { Link, useParams, useSearch } from "@tanstack/react-router";
import { ArrowLeft, Download } from "lucide-react";
import { DimensionsEditor, PassActions, PassBody } from "../../components/path/Passes";
import { PassDots, PrimaryControl } from "../../components/path/Primary";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { passes, usePaperPasses } from "../../lib/passes";

export function PassesPage() {
  const { paperId } = useParams({ from: "/read/$paperId/passes" });
  const { path } = useSearch({ from: "/read/$paperId/passes" });
  const id = Number(paperId);
  const toast = useToast((s) => s.show);
  const notes = useMutation({ mutationFn: () => passes.saveNotes(id), onSuccess: (name) => toast(`Saved ${name}`), onError: (e) => toast(e.message) });
  const q = usePaperPasses(id, path ?? null);
  const d = q.data;
  const p2 = d?.passes.find((p) => p.dimensions);
  const p5 = d?.passes.find((p) => p.key === "p5");
  return (
    <div className="wrap">
      <QueryState pending={q.isPending} error={q.error}>
        {d && (
          <>
            <header className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 flex-col items-start gap-1">
                <Button variant="ghost" size="sm" asChild>
                  <Link to="/read/$paperId" params={{ paperId }}>
                    <ArrowLeft size={15} strokeWidth={1.6} /> Back to the paper
                  </Link>
                </Button>
                <h1 className="font-paper" data-testid="passes-title">
                  {d.title}
                </h1>
                <span className="flex flex-wrap items-center gap-x-2 text-[13px] text-muted">
                  <span className="inline-flex items-center gap-2 whitespace-nowrap">
                    Five passes <PassDots strip={d.strip} />
                  </span>
                  {d.path && <> · dimensions of “{d.path.title}”</>}
                </span>
              </div>
              {d.path && <PrimaryControl pathId={d.path.id} paperId={id} state={d.path.state} />}
            </header>
            {!d.path && <Callout>This paper isn't on a path you've marked it primary on, so Pass 2 has no dimensions yet. The critique works anyway.</Callout>}
            <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
              {p2 && (
                <Card className="flex min-w-0 flex-col gap-3" data-testid="wide-p2">
                  <CardHeader title={<h2>Pass 2 · Mechanism</h2>} actions={d.path && <Pill>{d.path.title}</Pill>} />
                  <span className="text-xs text-muted">{p2.hint}</span>
                  {d.path && <DimensionsEditor data={d} />}
                  <PassActions data={d} n={2} />
                </Card>
              )}
              {p5 && (
                <Card className="flex min-w-0 flex-col gap-3" data-testid="wide-p5">
                  <CardHeader title={<h2>Pass 5 · One-page critique</h2>} actions={<Pill tone={d.done.includes(5) ? "good" : "neutral"}>{d.done.includes(5) ? "done" : d.strip[4]}</Pill>} />
                  <span className="text-xs text-muted">This feeds your question bank: select a line and send it there.</span>
                  <PassBody data={d} ps={p5} />
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <PassActions data={d} n={5} discussLabel="Discuss the critique" />
                    <Button size="sm" onClick={() => notes.mutate()} disabled={notes.isPending} data-testid="notes-export">
                      <Download size={14} strokeWidth={1.6} /> Export Markdown
                    </Button>
                  </div>
                </Card>
              )}
            </div>
          </>
        )}
      </QueryState>
    </div>
  );
}
