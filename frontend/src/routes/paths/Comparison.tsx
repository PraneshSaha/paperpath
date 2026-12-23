/** The path page's "Dimensions" view (docs/phases/M7.md §7.2): primary papers × this path's pass 2
 * dimensions, with the learner's answers. Editing happens in a paper's wide passes view. */
import { Link } from "@tanstack/react-router";
import { BusyPill } from "../../components/ui/pill";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { QueryState } from "../../components/ui/state";
import { Button } from "../../components/ui/button";
import { useComparison } from "../../lib/passes";
import type { Path } from "../../lib/paths";

export function ComparisonView({ p }: { p: Path }) {
  const primaries = p.nodes.filter((n) => n.primary === "primary");
  const q = useComparison(p.id, primaries.length > 0);
  if (!primaries.length)
    return (
      <Card>
        <Callout tone="info">
          Mark papers primary to compare them here, dimension by dimension.
          {p.nodes.some((n) => n.primary === "suggested") ? " PaperPath has suggested some: look for “Suggested” in the list." : ""}
        </Callout>
      </Card>
    );
  const first = primaries[0];
  return (
    <Card className="flex flex-col gap-3" data-testid="comparison">
      <CardHeader
        title={<h2>Compare by dimension</h2>}
        actions={
          <Button size="sm" asChild>
            <Link to="/read/$paperId/passes" params={{ paperId: String(first.paper_id) }} search={{ path: p.id, pass: 2 }}>
              Edit dimensions
            </Link>
          </Button>
        }
      />
      <p className="m-0 text-[13px] text-muted">Your Pass 2 answers for each primary paper, side by side. The dimensions belong to this path.</p>
      <QueryState pending={q.isPending} error={q.error}>
        {q.data && (
          <>
            {q.data.status === "proposing" && <BusyPill>Proposing dimensions for this path…</BusyPill>}
            {q.data.status === "no_model" && (
              <Callout tone="warn">
                No AI model is set up to propose dimensions ({q.data.error}). Add your own in a paper's wide passes view.
              </Callout>
            )}
            {q.data.status === "failed" && <Callout tone="warn">Proposing dimensions failed: {q.data.error} Try “Propose more” in the wide passes view.</Callout>}
            {q.data.dimensions.length > 0 && (
              <div className="overflow-x-auto">
                <table className="cmp-table min-w-[720px]">
                  <thead>
                    <tr>
                      <th>Paper</th>
                      {q.data.dimensions.map((d) => (
                        <th key={d.id} title={d.question}>
                          {d.name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {q.data.rows.map((r) => (
                      <tr key={r.paper_id}>
                        <td className="w-44">
                          <Link to="/read/$paperId/passes" params={{ paperId: String(r.paper_id) }} search={{ path: p.id, pass: 2 }} className="font-paper hover:underline">
                            {r.title.split(":")[0]}
                          </Link>{" "}
                          <span className="text-xs text-muted">{r.year ?? ""}</span>
                        </td>
                        {q.data.dimensions.map((d) =>
                          r.cells[d.id] ? (
                            <td key={d.id} className="text-[13px] whitespace-pre-wrap">
                              {r.cells[d.id]}
                            </td>
                          ) : (
                            <td key={d.id} className="empty text-[13px]">
                              not yet
                            </td>
                          ),
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </QueryState>
    </Card>
  );
}
