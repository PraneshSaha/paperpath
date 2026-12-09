import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "../components/ui/button";
import { Callout } from "../components/ui/callout";
import { Card, CardHeader, Label } from "../components/ui/card";
import { CodeBlock } from "../components/ui/code";
import { ErrorText, Field } from "../components/ui/field";
import { Page } from "../components/ui/page";
import { Pill } from "../components/ui/pill";
import { Toolbar } from "../components/ui/toolbar";
import { get, post, type DataSources, type Job } from "../lib/api";
import { useSSE } from "../lib/sse";
import { cn } from "../lib/utils";

const TOPICS = [
  ["rcnn", "R-CNN and region-based detection"],
  ["diffusion", "Diffusion models"],
  ["gnn", "Graph neural networks"],
  ["rlhf", "RLHF"],
  ["nerf", "Neural radiance fields"],
] as const;

interface PathNode {
  id: string;
  title: string;
  year: number | null;
  stage_idx: number;
  is_on_spine: boolean;
  is_anchor: boolean;
  branch_of: string | null;
  kind: string;
  rationale: string | null;
  scores: Record<string, number>;
}
interface PathView {
  id: string;
  title: string;
  nodes: PathNode[];
}
interface Check {
  name: string;
  ok: boolean;
  detail: string;
}

/** Dev-only, throwaway: run a golden topic as a job, watch the build log live, see the ordered spine. */
export function SpikeB() {
  const [topic, setTopic] = useState<string>("rcnn");
  const [jobId, setJobId] = useState<string | null>(null);
  const [log, setLog] = useState<string[]>([]);
  const [status, setStatus] = useState<Job["status"] | null>(null);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<unknown>(null);
  const ds = useQuery({ queryKey: ["data-sources"], queryFn: () => get<DataSources>("/settings/data-sources") });
  const job = useQuery({
    queryKey: ["job", jobId, status],
    queryFn: () => get<Job>(`/jobs/${jobId}`),
    enabled: Boolean(jobId) && (status === "succeeded" || status === "failed"),
  });
  const pathId = job.data?.result?.path_id as string | undefined;
  const path = useQuery({ queryKey: ["path", pathId], queryFn: () => get<PathView>(`/paths/${pathId}`), enabled: Boolean(pathId) });

  useSSE(
    (e) => {
      if (e.job_id !== jobId) return;
      if (e.type === "job.log") setLog((l) => [...l, String(e.message)]);
      if (e.type === "job.progress") {
        setProgress(Number(e.progress ?? 0));
        if (e.stage) setLog((l) => [...l, `— ${String(e.stage)} (${Math.round(Number(e.progress ?? 0) * 100)}%)`]);
      }
      if (e.type === "job.status") {
        setStatus(e.status as Job["status"]);
        if (e.status === "running") setLog((l) => (l.length ? l : ["worker picked up the job"]));
      }
    },
    ["job.log", "job.progress", "job.status"],
  );

  async function start() {
    setError(null);
    setLog([]);
    setProgress(0);
    setStatus("queued");
    try {
      const r = await post<{ id: string }>("/jobs", { kind: "path_build_spike", payload: { topic } });
      setJobId(r.id);
    } catch (e) {
      setError(e);
      setStatus(null);
    }
  }

  const running = status === "queued" || status === "running";
  const checks = (job.data?.result?.checks as Check[] | undefined) ?? [];
  return (
    <Page narrow title="Spike B: deterministic path builder" badges={<Pill tone="warn">dev view</Pill>} subtitle="Citation graph only, no LLM. The real path view lands in M3.">
      {ds.data && !ds.data.s2_key_masked && (
        <Callout tone="warn">
          No Semantic Scholar key is set, so this runs keyless: slow, and it may hit rate limits. Add one in Preferences → Data sources.
        </Callout>
      )}
      <Card>
        <Field label="Golden topic" htmlFor="spike-topic">
          <Toolbar>
            <select id="spike-topic" value={topic} onChange={(e) => setTopic(e.target.value)} disabled={running}>
              {TOPICS.map(([slug, label]) => (
                <option key={slug} value={slug}>
                  {label}
                </option>
              ))}
            </select>
            <Button variant="primary" onClick={start} disabled={running}>
              {running ? "Building…" : "Build path"}
            </Button>
            {jobId && running && <Button onClick={() => post(`/jobs/${jobId}/cancel`)}>Cancel</Button>}
            {status && <Pill tone={status === "succeeded" ? "good" : status === "failed" || status === "cancelled" ? "bad" : "acc"}>{status}</Pill>}
          </Toolbar>
        </Field>
      </Card>
      <ErrorText error={error} />
      {jobId && (
        <Card className="gap-2">
          <Label>Build log</Label>
          <div className="h-1.5 overflow-hidden rounded bg-surface-2">
            <i className="block h-full rounded bg-accent transition-[width]" style={{ width: `${Math.round(progress * 100)}%` }} />
          </div>
          <div aria-live="polite">
            <CodeBlock scroll muted>
              {log.join("\n") || (status === "queued" ? "queued, waiting for the worker…" : "starting…")}
            </CodeBlock>
          </div>
          {job.data?.error && <ErrorText error={job.data.error.replace(/^RuntimeError: /, "")} />}
        </Card>
      )}
      {checks.length > 0 && (
        <Card className="gap-2">
          <Label>Quality checks</Label>
          <ul className="flex flex-col gap-1 text-[13px]">
            {checks.map((c) => (
              <li key={c.name}>
                <span className={c.ok ? "text-good" : "text-bad"}>{c.ok ? "PASS" : "FAIL"}</span> {c.name} <span className="text-muted">{c.detail}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {path.data && <Spine nodes={path.data.nodes} />}
    </Page>
  );
}

function Spine({ nodes }: { nodes: PathNode[] }) {
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  let lastStage = -1;
  return (
    <div className="flex flex-col gap-2">
      <Label>Reading order</Label>
      {nodes.map((n) => {
        const header = n.is_on_spine && n.stage_idx !== lastStage;
        if (n.is_on_spine) lastStage = n.stage_idx;
        const parent = n.branch_of ? byId[n.branch_of] : null;
        return (
          <div key={n.id}>
            {header && <div className="mt-3 text-[13px] font-semibold text-accent">Stage {n.stage_idx + 1}</div>}
            <Card tight dashed={!n.is_on_spine} className={cn(!n.is_on_spine && "ml-7")}>
              <CardHeader
                title={
                  <>
                    <b className="font-paper">{n.title}</b>
                    <span className="text-muted">({n.year})</span>
                  </>
                }
                badges={
                  <>
                    {n.is_anchor && <Pill tone="acc">anchor</Pill>}
                    {n.kind === "frontier" && <Pill tone="good">frontier</Pill>}
                    {parent && <Pill>branch of {parent.title.slice(0, 32)}</Pill>}
                  </>
                }
              />
              <div className="font-mono text-xs text-muted">
                {["relevance", "citations", "influence", "centrality", "coverage"].map((k) => `${k.slice(0, 3)} ${(n.scores[k] ?? 0).toFixed(2)}`).join(" · ")}
              </div>
              {n.rationale && <div className="text-[13px] text-muted">{n.rationale}</div>}
            </Card>
          </div>
        );
      })}
    </div>
  );
}
