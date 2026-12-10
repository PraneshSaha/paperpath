/** Where an exercise runs (docs/phases/M6.md §1.1–1.3): the runner menu, the one-time upload notice for a
 * remote runner, the RunPod cost confirmation, and a remote run's status line. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Server } from "lucide-react";
import { useEffect, useState } from "react";
import type { Level, Run, RunpodConfirm } from "../../lib/impl";
import { minutes, money, runnerLabel, runners, useRunners, type Runner, type RunpodEstimate } from "../../lib/runners";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { MenuItem } from "../ui/menu";
import { Menu } from "../ui/menu";
import { Toolbar } from "../ui/toolbar";
import { useToast } from "../toast";

export function RunnerPicker({ lv, disabled }: { lv: Level; disabled?: boolean }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const rq = useRunners();
  const [pending, setPending] = useState<Runner | null>(null);
  const choose = useMutation({
    mutationFn: (id: string) => runners.choose(lv.id, id),
    onSuccess: (r) => {
      setPending(null);
      void qc.invalidateQueries({ queryKey: ["impl", "level", lv.id] });
      toast(`Runs of this exercise go to ${runnerLabel(r)}`);
    },
    onError: (e) => toast(e instanceof Error ? e.message : String(e)),
  });
  const list = (rq.data?.runners ?? []).filter((r) => r.kind !== "runpod" || rq.data?.runpod.has_key);
  const pick = (r: Runner) => (r.kind === "local" ? choose.mutate(r.id) : setPending(r));
  return (
    <>
      <Menu
        label="Runner"
        width={280}
        trigger={
          <>
            <Server size={13} aria-hidden />
            Runner: {runnerLabel(lv.runner)}
            {lv.runner.kind === "local" && lv.env?.status !== "ready" ? " (no env)" : ""}
          </>
        }
        buttonProps={{ size: "sm", variant: "ghost", disabled, "data-testid": "runner" } as never}
      >
        {(close) => (
          <>
            {list.map((r) => (
              <MenuItem
                key={r.id}
                onSelect={() => {
                  close();
                  if (r.id !== lv.runner.id) pick(r);
                }}
                hint={r.id === lv.runner.id ? "current" : r.is_default ? "default" : r.kind === "ssh" ? r.config.host : r.kind === "runpod" ? "pay per run" : undefined}
              >
                {runnerLabel(r)}
              </MenuItem>
            ))}
            <div className="mt-1 border-t border-line pt-1.5 text-[12px] text-muted">
              <Link to="/preferences/compute" className="text-accent hover:underline">
                Manage runners
              </Link>
            </div>
          </>
        )}
      </Menu>
      {pending && (
        <Drawer
          open
          onOpenChange={(v) => !v && setPending(null)}
          title={`Run this exercise on ${runnerLabel(pending)}?`}
          footer={
            <Toolbar>
              <Button variant="primary" onClick={() => choose.mutate(pending.id)} disabled={choose.isPending} data-testid="runner-confirm">
                Use {runnerLabel(pending)}
              </Button>
              <Button variant="ghost" onClick={() => setPending(null)}>
                Cancel
              </Button>
            </Toolbar>
          }
        >
          <div className="flex flex-col gap-3 text-[13.5px]" data-testid="runner-notice">
            <p>Each run uploads to {pending.kind === "ssh" ? <code>{pending.config.host}</code> : "a rented RunPod machine"}:</p>
            <ul className="list-disc pl-5">
              <li>this exercise's files and its hidden tests,</li>
              <li>the Python packages it needs (installed there once per environment),</li>
              {lv.level === 3 && <li>the dataset subset you picked.</li>}
            </ul>
            <p className="text-muted">Nothing else: no API keys, notes or papers. Results, logs and TensorBoard files come back here.</p>
            {pending.kind === "runpod" && (
              <Callout tone="warn">Each RunPod run costs money. You'll see the price and the most it can cost before it starts.</Callout>
            )}
            <ErrorText error={choose.error} />
          </div>
        </Drawer>
      )}
    </>
  );
}

/** The RunPod confirmation: live price, the longest the budget allows, the most it can cost, this month. */
export function RunpodConfirmDrawer({ lv, kind, onClose, onConfirm, busy }: { lv: Level; kind: "tests" | "train"; onClose: () => void; onConfirm: (c: RunpodConfirm) => void; busy: boolean }) {
  const [opt, setOpt] = useState<Partial<RunpodConfirm>>({});
  const est = useMutation({ mutationFn: (b: Partial<RunpodConfirm>) => runners.estimate(lv.id, b) });
  const { mutate } = est;
  useEffect(() => {
    mutate(opt);
  }, [mutate, opt]);
  const e: RunpodEstimate | undefined = est.data;
  const gpu = e?.gpus.find((g) => g.id === e.gpu_id);
  return (
    <Drawer
      open
      onOpenChange={(v) => !v && onClose()}
      title={kind === "train" ? "Train on RunPod?" : "Run the tests on RunPod?"}
      description="A pod is rented for this run and terminated when it ends."
      footer={
        <Toolbar>
          <Button
            variant="primary"
            disabled={!e || !e.ok || busy || est.isPending}
            onClick={() => e && onConfirm({ gpu_id: e.gpu_id, count: e.count, cloud: e.cloud, budget: e.budget, total: e.total })}
            data-testid="runpod-confirm"
          >
            {e ? `Start · up to ${money(e.total)}` : "Start"}
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
        </Toolbar>
      }
    >
      <div className="flex flex-col gap-3" data-testid="runpod-estimate">
        {est.isPending && !e && <p className="text-[13px] text-muted">Getting RunPod's current prices…</p>}
        <ErrorText error={est.error} />
        {e && (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="GPU" htmlFor="rc-gpu">
                <select id="rc-gpu" value={e.gpu_id} onChange={(x) => setOpt({ ...opt, gpu_id: x.target.value })}>
                  {e.gpus
                    .filter((g) => (e.cloud === "SECURE" ? g.secure : g.community))
                    .map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.name} · {money(e.cloud === "SECURE" ? g.secure : g.community)}/h
                      </option>
                    ))}
                </select>
              </Field>
              <Field label="Budget for this run (USD)" htmlFor="rc-budget">
                <input id="rc-budget" type="number" min={0.1} step={0.5} defaultValue={e.budget} onBlur={(x) => setOpt({ ...opt, budget: Number(x.target.value) })} data-testid="rc-budget" />
              </Field>
            </div>
            <dl className="kv" data-testid="runpod-numbers">
              <dt>Price</dt>
              <dd>
                {money(e.price_per_hr)} per hour · {e.count} × {gpu?.name ?? e.gpu_name} · {e.cloud === "SECURE" ? "secure" : "community"} cloud
              </dd>
              <dt>Longest run</dt>
              <dd>{minutes(e.max_minutes)}, including about 15 min to start the pod and install packages</dd>
              <dt>Most it can cost</dt>
              <dd>
                <strong data-testid="runpod-total">{money(e.total)}</strong> — the pod is stopped and terminated before it costs more
              </dd>
              <dt>This month</dt>
              <dd>
                {money(e.month_spent)} spent of a {money(e.monthly_cap)} cap
              </dd>
            </dl>
            {!e.ok && e.reason && (
              <Callout tone="bad" title="Can't start this run">
                {e.reason}
              </Callout>
            )}
            <p className="text-[12.5px] text-muted">
              If PaperPath stops checking on the pod (a crash, a closed laptop), the pod shuts itself down after 15 minutes, and never later than
              the deadline above.
            </p>
          </>
        )}
      </div>
    </Drawer>
  );
}

/** "On gpu-box" / "RunPod · RTX A4000 · $0.12 so far · stops by 14:20" */
export function RemoteStatus({ run }: { run: Run | null }) {
  const [, tick] = useState(0);
  const live = run?.status === "running" || run?.status === "provisioning";
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => tick((x) => x + 1), 5000);
    return () => clearInterval(t);
  }, [live]);
  const r = run?.remote;
  if (!run || !r) return null;
  if (r.kind === "ssh") return <span className="text-[12px] text-muted" data-testid="remote-status">on {r.host}</span>;
  const cost = run.cost_actual ?? null;
  const deadline = run.deadman_deadline ? new Date(run.deadman_deadline) : null;
  return (
    <span className="text-[12px] tabular-nums text-muted" data-testid="remote-status">
      RunPod{r.gpu ? ` · ${r.gpu}` : ""}
      {cost != null ? ` · ${money(cost)}${live ? " so far" : ""}` : run.cost_estimate != null ? ` · up to ${money(run.cost_estimate)}` : ""}
      {live && deadline ? ` · stops by ${deadline.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : ""}
      {!live && r.pod_id ? (r.terminated ? " · pod terminated" : " · terminating the pod…") : ""}
    </span>
  );
}
