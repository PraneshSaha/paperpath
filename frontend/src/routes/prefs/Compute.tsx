/** Preferences → Compute: the local runner (device, environments, disk use, clean up). SSH and RunPod: M6. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { bytes, impl } from "../../lib/impl";

export function ComputePrefs() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useQuery({ queryKey: ["compute"], queryFn: impl.compute });
  const test = useMutation({ mutationFn: impl.testLocal, onSuccess: () => void qc.invalidateQueries({ queryKey: ["compute"] }) });
  const clean = useMutation({
    mutationFn: () => impl.clean(30),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["compute"] });
      toast(r.removed.length ? `Removed ${r.removed.length} unused environment${r.removed.length === 1 ? "" : "s"}` : "Nothing to clean up");
    },
  });
  const d = q.data;
  const unused = d?.envs.filter((e) => !e.in_use && e.size_bytes).length ?? 0;
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {d && (
        <div className="flex flex-col gap-3">
          <Card role="region" aria-labelledby="local-h" data-testid="local-runner">
            <CardHeader
              title={<span id="local-h">Local runner</span>}
              badges={
                <>
                  <Pill tone="good">default</Pill>
                  {(test.data?.device ?? d.device) && <Pill tone="acc">device: {test.data?.device ?? d.device}</Pill>}
                </>
              }
            />
            <p className="text-[13.5px] text-muted">
              Exercises run on this machine: each run in a fresh folder with a clean environment (no API keys) and a time limit, using CUDA, then
              Apple's MPS, then the CPU, whichever torch finds. It isn't a security sandbox.
            </p>
            {!d.uv && <Callout tone="bad">uv isn't installed or on PATH, so exercise environments can't be created.</Callout>}
            <dl className="kv">
              <dt>Environments</dt>
              <dd data-testid="env-count">
                {d.envs.filter((e) => e.size_bytes).length} on disk · {bytes(d.disk_bytes)}
              </dd>
              <dt>Folder</dt>
              <dd>
                <code className="break-all">{d.envs_dir}</code>
              </dd>
            </dl>
            {d.envs.length > 0 && (
              <ul className="flex flex-col gap-1.5" aria-label="Environments">
                {d.envs.map((e) => (
                  <li key={e.hash} className="flex flex-wrap items-center gap-2 text-[13px]" data-testid="env-row">
                    <code>{e.hash.slice(0, 8)}</code>
                    <span className="min-w-0 flex-1 truncate text-muted" title={e.packages.join(" · ")}>
                      {e.packages.join(" · ")}
                    </span>
                    <span className="tabular-nums">{e.size_bytes ? bytes(e.size_bytes) : "not installed"}</span>
                    {!e.in_use && e.size_bytes ? <Pill tone="warn">unused</Pill> : null}
                  </li>
                ))}
              </ul>
            )}
            <Toolbar>
              <Button size="sm" onClick={() => test.mutate()} disabled={test.isPending} data-testid="compute-test">
                {test.isPending ? "Testing…" : "Test"}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => clean.mutate()} disabled={clean.isPending || unused === 0} title={unused ? undefined : "Every environment is used by an exercise"} data-testid="compute-clean">
                Clean unused environments
              </Button>
              {test.data && (
                <span className={test.data.ok ? "text-[13px] text-good" : "text-[13px] text-bad"} data-testid="compute-test-result">
                  {test.data.message}
                </span>
              )}
            </Toolbar>
            <ErrorText error={test.error ?? clean.error} />
          </Card>
          {["SSH", "RunPod"].map((k) => (
            <Card key={k} dashed className="gap-1.5">
              <CardHeader title={`${k} runner`} badges={<Pill>M6</Pill>} />
              <p className="text-[13px] text-muted">
                {k === "SSH" ? "Run exercises on your own GPU box over SSH." : "Rent a GPU for level-3 training, with a cost estimate, a budget cap and a dead-man switch."} Arrives
                in M6.
              </p>
            </Card>
          ))}
        </div>
      )}
    </QueryState>
  );
}
