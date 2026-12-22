/** Where an exercise runs (docs/phases/M6.md §1.1–1.3, M9a.md §9.3): the runner menu, the one-time upload
 * notice for a remote runner, the paid-run confirmation (one drawer for RunPod and Modal, for exercises and
 * experiments), and a remote run's status line. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Server } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import type { Level, PaidConfirm, Run } from "../../lib/impl";
import {
  isPaid,
  minutes,
  money,
  PROVIDER_NAME,
  runnerLabel,
  runners,
  useRunners,
  type Machine,
  type Owner,
  type PaidEstimate,
  type Provider,
  type Runner,
  type SessionLimits,
} from "../../lib/runners";
import { MachinePicker } from "./MachinePicker";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Menu, MenuItem } from "../ui/menu";
import { Toolbar } from "../ui/toolbar";
import { useToast } from "../toast";
import type { ContinueFrom } from "../../lib/journal";
import { bytes } from "../../lib/impl";
import { KEEP_UP_MINUTES, MODE_LABEL } from "../../lib/volumes";

/** Runners you can pick: archived ones never; a paid one once its key or token is saved. */
export function usableRunners(list: Runner[] | undefined): Runner[] {
  return (list ?? []).filter((r) => !r.is_archived && (!isPaid(r.kind) || r.has_key));
}

export const LEVEL3_MODAL = "Level 3 trains on a dataset, which doesn't go to Modal yet";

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
  const list = usableRunners(rq.data?.runners);
  const pick = (r: Runner) => (r.kind === "local" ? choose.mutate(r.id) : setPending(r));
  return (
    <>
      <Menu
        label="Runner"
        width={300}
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
            {list.map((r) => {
              const blocked = r.kind === "modal" && lv.level === 3;
              return (
                <MenuItem
                  key={r.id}
                  disabled={blocked}
                  title={blocked ? `${LEVEL3_MODAL}.` : undefined}
                  onSelect={() => {
                    close();
                    if (r.id !== lv.runner.id) pick(r);
                  }}
                  hint={
                    blocked
                      ? "not for level 3"
                      : r.id === lv.runner.id
                        ? "current"
                        : r.is_default
                          ? "default"
                          : r.kind === "ssh"
                            ? r.config.host
                            : isPaid(r.kind)
                              ? "pay per run"
                              : undefined
                  }
                >
                  {runnerLabel(r)}
                </MenuItem>
              );
            })}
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
            <p>
              Each run uploads to{" "}
              {pending.kind === "ssh" ? <code>{pending.config.host}</code> : pending.kind === "modal" ? "a Modal sandbox in your Modal account" : "a rented RunPod machine"}:
            </p>
            <ul className="list-disc pl-5">
              <li>this exercise's files and its hidden tests,</li>
              <li>the Python packages it needs ({pending.kind === "modal" ? "built into an image Modal keeps" : "installed there once per environment"}),</li>
              {lv.level === 3 && <li>the dataset subset you picked.</li>}
            </ul>
            <p className="text-muted">Nothing else: no API keys, notes or papers. Results, logs and TensorBoard files come back here.</p>
            {isPaid(pending.kind) && (
              <Callout tone="warn">Each {PROVIDER_NAME[pending.kind]} run costs money. You'll see the price and the most it can cost before it starts.</Callout>
            )}
            <ErrorText error={choose.error} />
          </div>
        </Drawer>
      )}
    </>
  );
}

const longDate = (iso?: string) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "");

/** The paid-run confirmation (docs/phases/M9a.md §9.8.2, §9.10): one drawer for RunPod and Modal, for an
 * exercise level or an experiment. The shared MachinePicker (preset from the experiment, else Compute's
 * defaults), then the rate, the longest run (or when the per-run limit stops it), the most it can cost, the
 * per-run limit, this month, and what closing PaperPath does. Estimating never saves; for an experiment, the
 * machine shown is saved when you press Start. The server re-prices the machine when the run starts.
 * `session` (M9b-2c, docs/phases/M9b.md §9b.3): a notebook kernel instead of a run: stop when idle, stop at
 * the latest after (within what the per-run limit buys), "it bills while it's on", the worst case = rate ×
 * deadline. `lead` goes above the machine (the notebook's "Where it runs"), `children` below the numbers. */
export function PaidConfirmDrawer({
  owner,
  provider,
  title,
  description,
  onClose,
  onConfirm,
  busy,
  continueFrom,
  session = false,
  lead,
  children,
}: {
  owner: Owner;
  provider: Provider;
  title: string;
  onClose: () => void;
  onConfirm: (c: PaidConfirm) => void;
  busy: boolean;
  /** the volume a Continue from attaches read-write (M9c-1): counted in the estimate */
  continueFrom?: ContinueFrom | null;
  description?: string;
  session?: boolean;
  lead?: ReactNode;
  children?: ReactNode;
}) {
  type Opt = { machine?: Machine; budget?: number; keep_minutes?: number; session?: SessionLimits };
  const [opt, setOpt] = useState<Opt>(session ? { session: { idle_minutes: 30, deadline_minutes: 240 } } : {});
  const cf = continueFrom ? { volume_id: continueFrom.volume_id, version: continueFrom.version } : undefined;
  const est = useMutation({ mutationFn: (b: Opt) => runners.estimate(owner, provider, { ...b, continue_from: cf }) });
  const { mutate } = est;
  useEffect(() => {
    mutate(opt);
  }, [mutate, opt]);
  const e: PaidEstimate | undefined = est.data;
  const modal = provider === "modal";
  // a deadline the per-run limit can't buy: step down to the longest one it can
  const most = e?.session?.max_deadline_minutes;
  useEffect(() => {
    if (!opt.session || most == null || opt.session.deadline_minutes <= most) return;
    const fit = DEADLINE_H.filter((h) => h * 60 <= most).pop();
    if (fit) setOpt((o) => ({ ...o, session: { ...o.session!, deadline_minutes: fit * 60 } }));
  }, [most, opt.session]);
  const sess = opt.session;
  return (
    <Drawer
      open
      onOpenChange={(v) => !v && onClose()}
      title={title}
      description={
        description ?? (modal ? "A Modal sandbox runs it, billed per second, with a hard time limit Modal enforces." : "A pod is rented for this run and terminated when it ends.")
      }
      footer={
        <Toolbar>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={!e || !e.ok || busy || est.isPending}
            onClick={() => e && onConfirm({ machine: e.machine, budget: e.budget, total: e.total, keep_minutes: opt.keep_minutes ?? 0, session: sess })}
            data-testid="paid-confirm"
          >
            {e ? (session ? `Start for at most ${money(e.total)}` : `Start · at most ${money(e.total)}`) : "Start"}
          </Button>
        </Toolbar>
      }
    >
      <div className="flex flex-col gap-3" data-testid="paid-estimate">
        {lead}
        {est.isPending && !e && <p className="text-[13px] text-muted">{modal ? "Working out the cost…" : "Getting RunPod's current prices…"}</p>}
        <ErrorText error={est.error} />
        {e && (
          <>
            <MachinePicker provider={provider} value={e.machine} quote={e} onChange={(m) => setOpt({ ...opt, machine: m })} idPrefix="pc" />
            {owner.kind === "experiment" && (
              <span className="text-[12px] text-muted" data-testid="pc-saves">
                {e.machine_source === "defaults" && !opt.machine ? "Your Compute defaults. " : ""}A machine changed here is saved for this experiment when you press Start. Cancel leaves it as it was.
              </span>
            )}
            {e.volumes && e.volumes.attached.length > 0 && (
              <VolumesUpload plan={e.volumes} keep={opt.keep_minutes ?? 0} onKeep={session ? undefined : (k) => setOpt({ ...opt, keep_minutes: k })} />
            )}
            {sess && <SessionFields value={sess} most={e.session?.max_deadline_minutes ?? null} budget={e.budget} onChange={(v) => setOpt({ ...opt, session: v })} />}
            <Field label="Per-run limit (USD)" htmlFor="pc-budget" hint="The run is stopped before it costs more.">
              <input id="pc-budget" type="number" min={0.1} step={0.5} defaultValue={e.budget} onBlur={(x) => setOpt({ ...opt, budget: Number(x.target.value) })} data-testid="pc-budget" />
            </Field>
            <dl className="kv" data-testid="paid-numbers">
              <dt>Rate</dt>
              <dd className="tabular-nums">
                {modal && e.rate_s != null ? `up to $${e.rate_s.toFixed(5)}/s · up to ${money(e.price_per_hr)}/hr` : `${money(e.price_per_hr)}/hr`} · {e.machine_name}
              </dd>
              {session ? (
                <>
                  <dt>While it's on</dt>
                  <dd data-testid="pc-bills">It bills while it's on, idle or not.</dd>
                </>
              ) : (
                <>
              <dt>Longest run</dt>
              <dd data-testid="pc-longest">
                {e.stops_after_minutes != null ? (
                  <>
                    <b className="text-warn">
                      stops after {minutes(e.stops_after_minutes)}: your per-run limit of {money(e.budget)}
                    </b>{" "}
                    (the time limit is {minutes(e.run_minutes ?? e.max_minutes)})
                  </>
                ) : modal ? (
                  `${minutes(e.run_minutes ?? e.max_minutes)}, the time limit; Modal stops the sandbox ${minutes(Math.max(0, e.max_minutes - (e.run_minutes ?? e.max_minutes)))} after it at the latest`
                ) : (
                  `${minutes(e.run_minutes ?? e.max_minutes)}, plus about ${minutes(Math.max(15, e.setup_minutes ?? 15))} to start the pod and install packages${e.volumes?.attached.length ? ", upload the volumes and keep time for their final sync" : ""}`
                )}
              </dd>
                </>
              )}
              <dt>At most</dt>
              <dd>
                <strong data-testid="paid-total">{money(e.total)}</strong>
                {session && sess
                  ? ` (${minutes(modal ? e.max_minutes : sess.deadline_minutes)} × ${money(e.price_per_hr)}/hr), held against your monthly cap while it's on`
                  : modal
                    ? " (the limits for the whole time; most runs cost less, and PaperPath records this worst case against your cap)"
                    : " — the pod is stopped and terminated before it costs more"}
              </dd>
              <dt>This month</dt>
              <dd data-testid="pc-month">
                {money(e.month_spent)} of {money(e.monthly_cap)} on {PROVIDER_NAME[provider]}, {session ? "live runs and sessions included" : "counting what live runs could still cost"}
              </dd>
              <dt>If you close PaperPath</dt>
              <dd>
                {session && modal
                  ? "The kernel keeps running and is picked up when you're back. The sandbox ends when the kernel stops (idle limit or deadline), and Modal ends it at its deadline at the latest."
                  : session
                  ? "The kernel keeps running and is picked up when you're back. The pod ends itself 10 minutes after the kernel stops (idle limit or deadline), and never later than its deadline."
                  : modal
                    ? "The run carries on; its result is collected next time you open PaperPath. You're charged at most to its time limit."
                    : "The pod shuts itself down after 15 minutes without PaperPath checking on it, and never later than its deadline."}
              </dd>
            </dl>
            {!e.ok && e.reason ? (
              <Callout tone="bad" title="Can't start this run">
                {e.reason}
              </Callout>
            ) : modal ? (
              <Callout tone="info">
                Estimated from Modal's published rates of {longDate(e.rates_as_of)}; your actual bill is on{" "}
                <a href="https://modal.com/settings/usage" target="_blank" rel="noreferrer" className="text-accent hover:underline">
                  Modal's usage page
                </a>
                .
              </Callout>
            ) : (
              <Callout tone="info">Prices from RunPod's live catalogue just now; the pod's own price is checked when it's created.</Callout>
            )}
            {children}
          </>
        )}
      </div>
    </Drawer>
  );
}

const IDLE_MIN = [15, 30, 60, 120];
const DEADLINE_H = [1, 2, 4, 8, 24];

/** A notebook session's limits (§9b.3): stop when idle; stop at the latest after (the deadlines the per-run
 * limit can buy). */
function SessionFields({ value, most, budget, onChange }: { value: SessionLimits; most: number | null; budget: number; onChange: (v: SessionLimits) => void }) {
  const hours = DEADLINE_H.filter((h) => most == null || h * 60 <= most || h * 60 === value.deadline_minutes);
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2" data-testid="pc-session">
      <Field label="Stop when idle for" htmlFor="pc-idle" hint="No cell running and none sent.">
        <select id="pc-idle" value={value.idle_minutes} onChange={(x) => onChange({ ...value, idle_minutes: Number(x.target.value) })} data-testid="pc-idle">
          {IDLE_MIN.map((m) => (
            <option key={m} value={m}>
              {minutes(m)}
            </option>
          ))}
        </select>
      </Field>
      <Field
        label="Stop at the latest after"
        htmlFor="pc-deadline"
        hint={`Even if cells are running.${most != null ? ` Your per-run limit (${money(budget)}) allows up to ${minutes(most)} on this machine.` : ""}`}
      >
        <select id="pc-deadline" value={value.deadline_minutes} onChange={(x) => onChange({ ...value, deadline_minutes: Number(x.target.value) })} data-testid="pc-deadline">
          {hours.map((h) => (
            <option key={h} value={h * 60}>
              {h} h
            </option>
          ))}
        </select>
      </Field>
    </div>
  );
}

/** The RunPod confirmation's volumes (docs/phases/M9c.md §c.3, §c.7): what's uploaded, roughly how long,
 * the final-sync reserve, and how long the pod waits to be collected if PaperPath is closed (billed). */
function VolumesUpload({ plan, keep, onKeep }: { plan: import("../../lib/volumes").VolumePlan; keep: number; onKeep?: (k: number) => void }) {
  const rw = plan.attached.some((v) => v.mode === "rw");
  const [lo, hi] = plan.upload_minutes;
  return (
    <div className="flex flex-col gap-2" data-testid="pc-volumes">
      <span className="text-[12.5px] font-semibold">Volumes · {plan.disk_gb} GB disk, sized for them</span>
      <dl className="kv">
        {plan.attached.map((v) => (
          <div key={v.name} className="contents">
            <dt className="font-mono">{v.name}</dt>
            <dd className="tabular-nums">
              {MODE_LABEL[v.mode].toLowerCase()} · {bytes(v.bytes)} up
            </dd>
          </div>
        ))}
        <dt>Upload, alongside the install</dt>
        <dd className="tabular-nums" data-testid="pc-upload">{plan.bytes ? (lo === hi ? `about ${minutes(hi)}` : `about ${lo}–${hi} min`) : "nothing to send"}</dd>
        {rw && (
          <>
            <dt>Final sync reserve</dt>
            <dd className="tabular-nums">{minutes(Math.round((plan.reserve_s - plan.keep_s) / 60))}, billed: the run stops early enough for it</dd>
            {keep > 0 && (
              <>
                <dt>Wait to be collected</dt>
                <dd className="tabular-nums">up to {minutes(keep)}, billed, counted in “At most”</dd>
              </>
            )}
          </>
        )}
      </dl>
      <span className="text-[12px] text-muted">
        RunPod pods have no disk of their own, so volumes are uploaded each run.{rw ? " Read-write changes come back every 10 minutes and when the run ends, while PaperPath is open." : ""}
      </span>
      {rw && onKeep && (
        <Field label="If PaperPath is closed when the run ends, keep the pod up to" htmlFor="pc-keep" hint="So the last changes can still be collected when you open it. Billed. Without it you keep the last sync (at most 10 min old).">
          <select id="pc-keep" value={keep} onChange={(x) => onKeep(Number(x.target.value))} data-testid="pc-keep">
            {KEEP_UP_MINUTES.map((m) => (
              <option key={m} value={m}>
                {m ? `${m} min` : "don't wait"}
              </option>
            ))}
          </select>
        </Field>
      )}
    </div>
  );
}

/** "on gpu-box" / "RunPod · RTX A4000 · $0.12 so far · stops by 14:20" / "Modal · A10 · $0.02 so far" */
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
  const ended = r.kind === "modal" ? (r.terminated ? " · sandbox ended" : " · ending the sandbox…") : r.pod_id ? (r.terminated ? " · pod terminated" : " · terminating the pod…") : "";
  return (
    <span className="text-[12px] tabular-nums text-muted" data-testid="remote-status">
      {PROVIDER_NAME[r.kind]}
      {r.machine_name || r.gpu ? ` · ${r.machine_name ?? r.gpu}` : ""}
      {cost != null ? ` · ${money(cost)}${live ? " so far" : ""}` : run.cost_estimate != null ? ` · up to ${money(run.cost_estimate)}` : ""}
      {live && deadline ? ` · stops by ${deadline.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : ""}
      {!live ? ended : ""}
    </span>
  );
}
