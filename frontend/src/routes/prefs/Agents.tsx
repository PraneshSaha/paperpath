import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Card, CardHeader, Label } from "../../components/ui/card";
import { CodeBlock } from "../../components/ui/code";
import { ErrorText } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { get, type AgentInfo, type AgentPreview } from "../../lib/api";
import { cn } from "../../lib/utils";
import { MyAgents } from "./MyAgents";

export function Agents() {
  const agents = useQuery({ queryKey: ["agents"], queryFn: () => get<AgentInfo[]>("/agents") });
  const [sel, setSel] = useState<string | null>(null);
  const current = sel ?? agents.data?.[0]?.id ?? null;
  const preview = useQuery({
    queryKey: ["agent-preview", current],
    queryFn: () => get<AgentPreview>(`/agents/${current}/preview`),
    enabled: Boolean(current),
  });
  const a = agents.data?.find((x) => x.id === current);
  return (
    <div className="flex flex-col gap-4">
    <MyAgents />
    <details className="flex flex-col gap-3" data-testid="agent-definitions">
    <summary className="cursor-pointer text-[13px] font-medium text-muted">Agent definitions: every prompt PaperPath uses, rendered</summary>
    <QueryState pending={agents.isPending} error={agents.error}>
    <div className="mt-3 grid grid-cols-[240px_minmax(0,1fr)] gap-4 max-[760px]:grid-cols-1">
      <ul className="card flex flex-col gap-0.5 self-start p-2" aria-label="Agents">
        {agents.data?.map((x) => (
          <li key={x.id}>
            <button
              className={cn("flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-surface-2", x.id === current && "bg-accent-weak text-accent")}
              onClick={() => setSel(x.id)}
            >
              <span className="font-mono">{x.id}</span>
              <span className="text-xs text-muted">v{x.version}</span>
            </button>
          </li>
        ))}
      </ul>
      {a && (
        <div className="flex min-w-0 flex-col gap-3">
          <Card className="gap-2">
            <CardHeader
              title={<h2 className="font-mono">{a.id}</h2>}
              badges={
                <>
                  <Pill>v{a.version}</Pill>
                  <Pill tone="acc">role: {a.role}</Pill>
                  {a.is_probe && <Pill tone="warn">spike probe</Pill>}
                </>
              }
            />
            <p className="text-[13px] text-muted">{a.description}</p>
            <dl className="kv">
              <dt>Deps</dt>
              <dd className="font-mono">{a.deps}</dd>
              <dt>Output</dt>
              <dd className="font-mono">{a.output}</dd>
              <dt>Capabilities</dt>
              <dd>{a.capabilities.join(", ") || "—"}</dd>
            </dl>
          </Card>
          <Card className="gap-2">
            <Label>Rendered prompt (fixture: default)</Label>
            {preview.isPending && <p className="text-muted">Rendering…</p>}
            <ErrorText error={preview.error} />
            {preview.data && (
              <>
                <h3>Instructions</h3>
                <CodeBlock>{preview.data.instructions}</CodeBlock>
                <h3>User message</h3>
                <CodeBlock>{preview.data.user_message || "(none)"}</CodeBlock>
              </>
            )}
          </Card>
        </div>
      )}
    </div>
    </QueryState>
    </details>
    </div>
  );
}
