/** Runs: every exercise and experiment run, and every notebook kernel session (type "notebook", M9b-2c), on
 * every runner, newest first, with spend per paid provider (docs/phases/M6.md §1.3, M9a.md §9.1). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { EmptyState } from "../../components/ui/bits";
import { Page } from "../../components/ui/page";
import { TabNav, type Tab } from "../../components/ui/tabs";
import { Pill, type Tone } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Button } from "../../components/ui/button";
import { impl } from "../../lib/impl";
import { notebooks } from "../../lib/notebooks";
import { isPaid, minutes, money, PROVIDER_NAME, runnerLabel, runners, type RunItem } from "../../lib/runners";
import { useSSE } from "../../lib/sse";

const TONE: Record<string, Tone> = { ended: "neutral",  succeeded: "good", failed: "bad", timed_out: "bad", cancelled: "warn", running: "acc", provisioning: "acc", queued: "neutral" };
const LABEL: Record<string, string> = { succeeded: "passed", timed_out: "time limit", cancelled: "stopped", provisioning: "starting pod" };

const ENDED: Record<string, string> = { stopped: "stopped", idle: "idle", deadline: "deadline", lost: "lost", crashed: "crashed", failed: "didn't start" };

function result(r: RunItem): string {
  if (r.kind === "notebook") return r.status === "running" ? "running" : `ended (${ENDED[r.end_reason ?? ""] ?? r.end_reason ?? "?"})`;
  if (["cancelled", "timed_out", "running", "queued", "provisioning"].includes(r.status)) return LABEL[r.status] ?? r.status;
  if (r.kind === "train") return r.status === "succeeded" ? "training finished" : (LABEL[r.status] ?? r.status);
  if (r.kind === "command") return r.status === "succeeded" ? "finished" : (LABEL[r.status] ?? r.status);
  if (r.total) return `${r.passed ?? 0} / ${r.total} tests`;
  return LABEL[r.status] ?? r.status;
}

export const RUNS_TABS: readonly Tab[] = [
  ["/runs", "Runs"],
  ["/runs/volumes", "Volumes"],
];

export function RunsPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["runs"], queryFn: runners.runs, refetchInterval: 15000 });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["runs"] }), ["impl.changed", "compute.changed", "journal.changed", "notebook.kernel"]);
  const runs = q.data?.runs ?? [];
  return (
    <Page
      title="Runs"
      subtitle="Exercise and experiment runs and notebook kernels, on every runner. Remote ones keep going when you close PaperPath."
      badges={q.data ? Object.entries(q.data.spent ?? { runpod: q.data.month_spent }).map(([p, usd]) => <Pill key={p}>{PROVIDER_NAME[p as keyof typeof PROVIDER_NAME] ?? p} this month: {money(usd)}</Pill>) : undefined}
    >
      <TabNav tabs={RUNS_TABS} label="Runs" />
      <QueryState pending={q.isPending} error={q.error}>
        {runs.length === 0 ? (
          <EmptyState title="No runs yet">Runs appear here when you press Run tests or Train on an exercise, or Run on an experiment.</EmptyState>
        ) : (
          <div className="card overflow-x-auto p-0">
            <table className="runs-table w-full text-[13px]" data-testid="runs-table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>What</th>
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
                      {r.kind === "notebook" && r.experiment ? (
                        <>
                          <Link to="/journal/$expId/files" params={{ expId: r.experiment.id }} search={r.notebook ? { path: r.notebook } : {}} className="font-mono text-accent hover:underline">
                            {r.notebook}
                          </Link>{" "}
                          <Pill tone="acc">notebook</Pill>
                          <span className="text-muted"> · {r.experiment.title}</span>
                        </>
                      ) : r.experiment ? (
                        <>
                          <Pill tone="acc">experiment</Pill>{" "}
                          <Link to="/journal/$expId" params={{ expId: r.experiment.id }} className="text-accent hover:underline">
                            {r.experiment.title}
                          </Link>
                        </>
                      ) : r.path_id && r.node_id ? (
                        <>
                          <Link to="/paths/$pathId/papers/$nodeId/reproduce" params={{ pathId: r.path_id, nodeId: r.node_id }} search={{ level: r.level ?? 1 }} className="text-accent hover:underline">
                            {r.paper_title ?? "Paper"}
                          </Link>
                          <span className="text-muted"> · level {r.level}</span>
                        </>
                      ) : (
                        <span className="text-muted">{r.paper_title ?? "Removed"}</span>
                      )}
                    </td>
                    <td>{r.kind === "notebook" ? "Notebook" : r.kind === "train" ? "Train" : r.kind === "command" ? "Command" : "Tests"}</td>
                    <td className="whitespace-nowrap">
                      {r.runner_kind ? runnerLabel({ kind: r.runner_kind, name: r.runner ?? "" }) : (r.runner ?? "Local")}
                      {(r.remote?.machine_name ?? r.remote?.gpu) && <span className="text-muted"> · {r.remote?.machine_name ?? r.remote?.gpu}</span>}
                    </td>
                    <td>
                      <Pill tone={TONE[r.status] ?? "neutral"}>{result(r)}</Pill>
                    </td>
                    <td className="text-right tabular-nums">{r.seconds != null ? (r.seconds < 90 ? `${r.seconds.toFixed(1)} s` : minutes(r.seconds / 60)) : "—"}</td>
                    <td className="text-right tabular-nums">
                      {isPaid(r.runner_kind) ? money(r.cost_actual ?? r.cost_estimate) : "—"}
                      {isPaid(r.runner_kind) && r.cost_actual == null && r.cost_estimate != null && <span className="text-muted"> est.</span>}
                    </td>
                    <td className="text-right">
                      {["running", "queued", "provisioning"].includes(r.status) &&
                        (r.kind === "notebook" && r.experiment ? <StopKernel eid={r.experiment.id} path={r.notebook ?? ""} /> : <StopButton id={r.id} />)}
                    </td>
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

/** A notebook's kernel: Stop pulls outputs/, then releases its machine. */
function StopKernel({ eid, path }: { eid: string; path: string }) {
  const qc = useQueryClient();
  const stop = useMutation({ mutationFn: () => notebooks.kernel(eid, path, "stop"), onSettled: () => void qc.invalidateQueries({ queryKey: ["runs"] }) });
  return (
    <Button size="sm" variant="danger" onClick={() => stop.mutate()} disabled={stop.isPending} data-testid="runs-stop-kernel">
      {stop.isPending ? "Stopping…" : "Stop"}
    </Button>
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
