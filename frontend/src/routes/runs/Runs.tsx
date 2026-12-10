/** Runs: every exercise run on every runner, newest first, with RunPod spend (docs/phases/M6.md §1.3). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { EmptyState } from "../../components/ui/bits";
import { Page } from "../../components/ui/page";
import { Pill, type Tone } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Button } from "../../components/ui/button";
import { impl } from "../../lib/impl";
import { minutes, money, runners, type RunItem } from "../../lib/runners";
import { useSSE } from "../../lib/sse";

const TONE: Record<string, Tone> = { succeeded: "good", failed: "bad", timed_out: "bad", cancelled: "warn", running: "acc", provisioning: "acc", queued: "neutral" };
const LABEL: Record<string, string> = { succeeded: "passed", timed_out: "time limit", cancelled: "stopped", provisioning: "starting pod" };

function result(r: RunItem): string {
  if (["cancelled", "timed_out", "running", "queued", "provisioning"].includes(r.status)) return LABEL[r.status] ?? r.status;
  if (r.kind === "train") return r.status === "succeeded" ? "training finished" : (LABEL[r.status] ?? r.status);
  if (r.total) return `${r.passed ?? 0} / ${r.total} tests`;
  return LABEL[r.status] ?? r.status;
}

export function RunsPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["runs"], queryFn: runners.runs, refetchInterval: 15000 });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["runs"] }), ["impl.changed", "compute.changed"]);
  const runs = q.data?.runs ?? [];
  return (
    <Page title="Runs" subtitle="Every test and training run, on every runner." badges={q.data ? <Pill>RunPod this month: {money(q.data.month_spent)}</Pill> : undefined}>
      <QueryState pending={q.isPending} error={q.error}>
        {runs.length === 0 ? (
          <EmptyState title="No runs yet">Runs appear here when you press Run tests or Train on an exercise.</EmptyState>
        ) : (
          <div className="card overflow-x-auto p-0">
            <table className="runs-table w-full text-[13px]" data-testid="runs-table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Exercise</th>
                  <th>Run</th>
                  <th>Runner</th>
                  <th>Result</th>
                  <th className="text-right">Time</th>
                  <th className="text-right">Cost</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id} data-testid="run-row">
                    <td className="whitespace-nowrap tabular-nums text-muted">{new Date(r.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</td>
                    <td className="min-w-[220px]">
                      <Link to="/paths/$pathId/papers/$nodeId/implement" params={{ pathId: r.path_id, nodeId: r.node_id }} search={{ level: r.level }} className="text-accent hover:underline">
                        {r.paper_title ?? "Paper"}
                      </Link>
                      <span className="text-muted"> · level {r.level}</span>
                    </td>
                    <td>{r.kind === "train" ? "Train" : "Tests"}</td>
                    <td className="whitespace-nowrap">
                      {r.runner_kind === "runpod" ? "RunPod" : (r.runner ?? "Local")}
                      {r.remote?.gpu && <span className="text-muted"> · {r.remote.gpu}</span>}
                    </td>
                    <td>
                      <Pill tone={TONE[r.status] ?? "neutral"}>{result(r)}</Pill>
                    </td>
                    <td className="text-right tabular-nums">{r.seconds != null ? (r.seconds < 90 ? `${r.seconds.toFixed(1)} s` : minutes(r.seconds / 60)) : "—"}</td>
                    <td className="text-right tabular-nums">
                      {r.runner_kind === "runpod" ? money(r.cost_actual ?? r.cost_estimate) : "—"}
                      {r.runner_kind === "runpod" && r.cost_actual == null && r.cost_estimate != null && <span className="text-muted"> est.</span>}
                    </td>
                    <td className="text-right">{["running", "queued", "provisioning"].includes(r.status) && <StopButton id={r.id} />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </QueryState>
    </Page>
  );
}

function StopButton({ id }: { id: string }) {
  const qc = useQueryClient();
  const stop = useMutation({ mutationFn: () => impl.stop(id), onSettled: () => void qc.invalidateQueries({ queryKey: ["runs"] }) });
  return (
    <Button size="sm" variant="danger" onClick={() => stop.mutate()} disabled={stop.isPending} data-testid="runs-stop">
      {stop.isPending ? "Stopping…" : "Stop"}
    </Button>
  );
}
