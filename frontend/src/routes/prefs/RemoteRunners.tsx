/** Preferences → Compute: SSH hosts, RunPod, Modal and spending per provider (docs/phases/M6.md §1.1–1.3,
 * M9a.md §9.3). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { Toolbar } from "../../components/ui/toolbar";
import { money, runners, type ModalSettings, type Runner, type RunpodSettings, type SshIn } from "../../lib/runners";

function useRefresh() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["runners"] });
    void qc.invalidateQueries({ queryKey: ["compute"] });
  };
}

export function SshRunners({ list }: { list: Runner[] }) {
  const ssh = list.filter((r) => r.kind === "ssh");
  const [adding, setAdding] = useState(false);
  return (
    <Card role="region" aria-labelledby="ssh-h" data-testid="ssh-runners">
      <CardHeader
        title={<span id="ssh-h">SSH hosts</span>}
        actions={
          !adding && (
            <Button size="sm" onClick={() => setAdding(true)} data-testid="ssh-add">
              Add host
            </Button>
          )
        }
      />
      <p className="text-[13.5px] text-muted">
        Run exercises on your own GPU machine. PaperPath uses your ssh setup (keys, <code>~/.ssh/config</code>, known hosts) and never asks for
        a password. The host needs <code>uv</code> on its PATH; each environment is built there once, and runs go to the remote folder you
        choose (<code>~/.paperpath-remote</code> unless you change it).
      </p>
      {adding && <SshForm onDone={() => setAdding(false)} />}
      {ssh.length === 0 && !adding && <p className="text-[13px] text-muted">No hosts yet.</p>}
      {ssh.map((r) => (
        <SshRow key={r.id} r={r} />
      ))}
    </Card>
  );
}

function SshForm({ init, id, onDone }: { init?: SshIn; id?: string; onDone: () => void }) {
  const refresh = useRefresh();
  const toast = useToast((s) => s.show);
  const [f, setF] = useState<SshIn>(init ?? { host: "", user: "", port: null, key_path: "", remote_dir: ".paperpath-remote", name: "" });
  const save = useMutation({
    mutationFn: () => {
      const body = { ...f, port: f.port || null, user: f.user || undefined, key_path: f.key_path || undefined, name: f.name || undefined };
      return id ? runners.update(id, body) : runners.addSsh(body);
    },
    onSuccess: (r) => {
      refresh();
      toast(id ? "Host saved" : `Added ${r.name}. Press Test to check it.`);
      onDone();
    },
  });
  const set = (k: keyof SshIn) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: k === "port" ? (e.target.value ? Number(e.target.value) : null) : e.target.value });
  return (
    <form
      className="flex flex-col gap-3 rounded-md border border-line p-3"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      data-testid="ssh-form"
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Host" htmlFor="ssh-host" hint="A name from ~/.ssh/config, or an address">
          <input id="ssh-host" required value={f.host} onChange={set("host")} autoComplete="off" spellCheck={false} />
        </Field>
        <Field label="Name" htmlFor="ssh-name" hint="Optional; the host by default">
          <input id="ssh-name" value={f.name ?? ""} onChange={set("name")} />
        </Field>
        <Field label="User" htmlFor="ssh-user" hint="Optional">
          <input id="ssh-user" value={f.user ?? ""} onChange={set("user")} autoComplete="off" spellCheck={false} />
        </Field>
        <Field label="Port" htmlFor="ssh-port" hint="Optional">
          <input id="ssh-port" type="number" min={1} max={65535} value={f.port ?? ""} onChange={set("port")} />
        </Field>
        <Field label="Key file" htmlFor="ssh-key" hint="Optional; your ssh config's key otherwise">
          <input id="ssh-key" value={f.key_path ?? ""} onChange={set("key_path")} placeholder="~/.ssh/id_ed25519" spellCheck={false} />
        </Field>
        <Field label="Remote folder" htmlFor="ssh-dir" hint="Relative to your home directory, or absolute">
          <input id="ssh-dir" value={f.remote_dir ?? ""} onChange={set("remote_dir")} spellCheck={false} />
        </Field>
      </div>
      <ErrorText error={save.error} />
      <Toolbar>
        <Button type="submit" size="sm" variant="primary" disabled={save.isPending || !f.host.trim()} data-testid="ssh-save">
          {save.isPending ? "Saving…" : "Save"}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </Toolbar>
    </form>
  );
}

function SshRow({ r }: { r: Runner }) {
  const refresh = useRefresh();
  const toast = useToast((s) => s.show);
  const [editing, setEditing] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const test = useMutation({ mutationFn: () => runners.test(r.id), onSettled: refresh });
  const def = useMutation({ mutationFn: () => runners.makeDefault(r.id), onSuccess: () => (refresh(), toast(`${r.name} is the default runner`)) });
  const remove = useMutation({
    mutationFn: () => runners.remove(r.id),
    onSuccess: (x) => {
      refresh();
      toast(x.result === "archived" ? `Removed ${r.name} (its past runs are kept)` : `Removed ${r.name}`);
    },
  });
  const last = test.data ?? r.config.last_test ?? null;
  const c = r.config;
  if (editing)
    return (
      <SshForm
        id={r.id}
        init={{ host: c.host ?? "", user: c.user ?? "", port: c.port ?? null, key_path: c.key_path ?? "", remote_dir: c.remote_dir ?? "", name: r.name }}
        onDone={() => setEditing(false)}
      />
    );
  return (
    <div className="flex flex-col gap-2 rounded-md border border-line p-3" data-testid="ssh-row">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-[14px]">{r.name}</strong>
        <code className="text-[12.5px] text-muted">
          {c.user ? `${c.user}@` : ""}
          {c.host}
          {c.port ? `:${c.port}` : ""}
        </code>
        {r.is_default && <Pill tone="good">default</Pill>}
        {last && (
          <Pill tone={last.ok ? "good" : "bad"} className="ml-auto">
            {last.ok ? "reachable" : "failed"}
          </Pill>
        )}
      </div>
      {last && (
        <p className={last.ok ? "text-[13px] text-muted" : "text-[13px] text-bad"} data-testid="ssh-test-result">
          {last.message}
          {last.ok && last.info?.gpus?.length ? ` GPU: ${last.info.gpus.join(", ")}.` : ""}
        </p>
      )}
      {confirmRemove ? (
        <Callout tone="warn" title={`Remove ${r.name}?`}>
          <div className="flex flex-col gap-2">
            <span>Exercises using it go back to the default runner. Files on the host are left alone.</span>
            <Toolbar>
              <Button size="sm" variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending} data-testid="ssh-remove-confirm">
                Remove
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(false)}>
                Keep it
              </Button>
            </Toolbar>
          </div>
        </Callout>
      ) : (
        <Toolbar>
          <Button size="sm" onClick={() => test.mutate()} disabled={test.isPending} data-testid="ssh-test">
            {test.isPending ? "Testing…" : "Test"}
          </Button>
          {!r.is_default && (
            <Button size="sm" variant="ghost" onClick={() => def.mutate()} disabled={def.isPending}>
              Make default
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
            Edit
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(true)} data-testid="ssh-remove">
            Remove
          </Button>
        </Toolbar>
      )}
      <ErrorText error={test.error ?? def.error ?? remove.error} />
    </div>
  );
}

export function RunpodRunner({ s, row }: { s: RunpodSettings; row: Runner | undefined }) {
  const refresh = useRefresh();
  const toast = useToast((x) => x.show);
  const [key, setKey] = useState("");
  const [draft, setDraft] = useState<Partial<RunpodSettings>>({});
  const v = { ...s, ...draft };
  const gpus = useMutation({ mutationFn: runners.gpus });
  const save = useMutation({
    mutationFn: () => runners.saveRunpod({ ...draft, ...(key.trim() ? { api_key: key.trim() } : {}) }),
    onSuccess: () => {
      setKey("");
      setDraft({});
      refresh();
      toast("RunPod settings saved");
    },
  });
  const sweep = useMutation({
    mutationFn: runners.sweep,
    onSuccess: (r) => {
      refresh();
      toast(!r.checked ? (r.error ?? "Couldn't check RunPod") : r.terminated.length ? `Terminated ${r.terminated.length} leftover pod${r.terminated.length === 1 ? "" : "s"}` : "No leftover pods");
    },
  });
  const swept = row?.config.last_sweep;
  const opts = gpus.data?.gpus ?? [];
  return (
    <Card role="region" aria-labelledby="rp-h" data-testid="runpod-runner">
      <CardHeader
        title={<span id="rp-h">RunPod</span>}
        badges={
          <>
            {s.has_key ? <Pill tone="good">key saved</Pill> : <Pill>no key</Pill>}
            <Pill tone={s.month_spent >= s.monthly_cap ? "bad" : "neutral"}>
              {s.month}: {money(s.month_spent)} of {money(s.monthly_cap)}
            </Pill>
          </>
        }
      />
      <p className="text-[13.5px] text-muted">
        Rent a GPU for a level-3 training run. Every run shows its price and the most it can cost before anything starts. The pod is terminated
        when the run ends, and it switches itself off at the budget's deadline or when PaperPath stops checking on it (a dead-man switch), so
        a crash here can't leave it billing.
      </p>
      {swept && swept.terminated.length > 0 && (
        <Callout tone="warn" title="Leftover pods were terminated">
          {swept.terminated.map((p) => p.name).join(", ")}: running with no live run behind it.
        </Callout>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="API key" htmlFor="rp-key" hint={s.has_key ? `Saved (${s.key_hint}). Type a new one to replace it.` : "From runpod.io → Settings → API keys. Stored in your system keychain."}>
          <input id="rp-key" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder={s.has_key ? "••••••••" : ""} data-testid="rp-key" />
        </Field>
        <Field label="GPU" htmlFor="rp-gpu" hint={opts.length ? "Prices per GPU per hour" : undefined}>
          <div className="flex gap-2">
            {opts.length ? (
              <select id="rp-gpu" value={v.gpu_id} onChange={(e) => setDraft({ ...draft, gpu_id: e.target.value })} className="min-w-0 flex-1">
                {/* only GPUs this cloud offers (the drawer lists the same), plus the one already chosen */}
                {opts.filter((g) => (v.cloud === "SECURE" ? g.secure : g.community) != null || g.id === v.gpu_id).map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.name} · {g.memory ?? "?"} GB · {money(v.cloud === "SECURE" ? g.secure : g.community)}/h
                  </option>
                ))}
              </select>
            ) : (
              <input id="rp-gpu" value={v.gpu_id} onChange={(e) => setDraft({ ...draft, gpu_id: e.target.value })} className="min-w-0 flex-1" spellCheck={false} />
            )}
            <Button type="button" size="sm" variant="ghost" onClick={() => gpus.mutate()} disabled={!s.has_key || gpus.isPending} title={s.has_key ? undefined : "Save a key first"}>
              {gpus.isPending ? "Loading…" : "Prices"}
            </Button>
          </div>
        </Field>
        <Field label="Cloud" htmlFor="rp-cloud" hint="Secure is dearer and more reliable">
          <select id="rp-cloud" value={v.cloud} onChange={(e) => setDraft({ ...draft, cloud: e.target.value as "SECURE" | "COMMUNITY" })}>
            <option value="SECURE">Secure cloud</option>
            <option value="COMMUNITY">Community cloud</option>
          </select>
        </Field>
        <Field label="GPUs per run" htmlFor="rp-count">
          <input id="rp-count" type="number" min={1} max={8} value={v.count} onChange={(e) => setDraft({ ...draft, count: Number(e.target.value) })} className="w-24" />
        </Field>
        <Field label="Budget per run (USD)" htmlFor="rp-budget" hint="The run stops, and the pod is terminated, before it costs more">
          <input id="rp-budget" type="number" min={0.1} step={0.5} value={v.budget} onChange={(e) => setDraft({ ...draft, budget: Number(e.target.value) })} className="w-28" data-testid="rp-budget" />
        </Field>
        <Field label="Monthly cap (USD)" htmlFor="rp-cap" hint="No new run starts once a run could take the month over it">
          <input id="rp-cap" type="number" min={1} step={5} value={v.monthly_cap} onChange={(e) => setDraft({ ...draft, monthly_cap: Number(e.target.value) })} className="w-28" data-testid="rp-cap" />
        </Field>
      </div>
      <ErrorText error={save.error ?? gpus.error ?? sweep.error} />
      <Toolbar>
        <Button size="sm" variant="primary" onClick={() => save.mutate()} disabled={save.isPending || (!key.trim() && Object.keys(draft).length === 0)} data-testid="rp-save">
          {save.isPending ? "Saving…" : "Save"}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => sweep.mutate()} disabled={!s.has_key || sweep.isPending} title="Terminate PaperPath pods that have no live run" data-testid="rp-sweep">
          {sweep.isPending ? "Checking…" : "Check for leftover pods"}
        </Button>
        {swept?.at && <span className="text-[12px] text-muted">Last checked {new Date(swept.at).toLocaleString()}</span>}
      </Toolbar>
    </Card>
  );
}

/** Spending this month, per paid provider, against its cap (a paid run never starts if it could cross it). */
export function Spending({ runpod, modal }: { runpod: RunpodSettings; modal: ModalSettings }) {
  const rows = [
    { name: "RunPod", spent: runpod.month_spent, cap: runpod.monthly_cap },
    { name: "Modal", spent: modal.month_spent, cap: modal.monthly_cap },
  ];
  const month = new Date(runpod.month + "-01T00:00:00").toLocaleDateString([], { month: "long", year: "numeric" });
  return (
    <Card role="region" aria-labelledby="spend-h" data-testid="spending">
      <CardHeader title={<span id="spend-h">Spending this month</span>} actions={<span className="text-[12.5px] text-muted">{month}</span>} />
      <div className="overflow-x-auto">
        <table className="runs-table w-full text-[13px]">
          <thead>
            <tr>
              <th>Provider</th>
              <th className="text-right">Spent</th>
              <th className="text-right">Monthly cap</th>
              <th className="w-[40%]">Used</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const pct = Math.min(100, r.cap ? (r.spent / r.cap) * 100 : 0);
              return (
                <tr key={r.name} data-testid="spend-row">
                  <td>{r.name}</td>
                  <td className="text-right tabular-nums">{money(r.spent)}</td>
                  <td className="text-right tabular-nums">{money(r.cap)}</td>
                  <td>
                    <div className="h-1.5 w-full min-w-[80px] overflow-hidden rounded-full bg-surface-2" role="meter" aria-label={`${r.name} used`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
                      <div className={pct >= 100 ? "h-full bg-bad" : "h-full bg-accent"} style={{ width: `${pct}%` }} />
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-[12.5px] text-muted">A paid run never starts if it could take a provider over its cap.</p>
    </Card>
  );
}

/** Modal: the token (two write-only parts), Save and test, default GPU, per-run limit, monthly cap, and the
 * sweep for leftover sandboxes (only this install's are ended). */
export function ModalRunner({ s }: { s: ModalSettings }) {
  const refresh = useRefresh();
  const toast = useToast((x) => x.show);
  const [tid, setTid] = useState("");
  const [sec, setSec] = useState("");
  const [draft, setDraft] = useState<Partial<ModalSettings>>({});
  const v = { ...s, ...draft };
  const save = useMutation({
    mutationFn: async () => {
      const out = await runners.saveModal({
        ...(draft.gpu !== undefined ? { gpu: draft.gpu } : {}),
        ...(draft.budget !== undefined ? { budget: draft.budget } : {}),
        ...(draft.monthly_cap !== undefined ? { monthly_cap: draft.monthly_cap } : {}),
        ...(tid.trim() || sec.trim() ? { token_id: tid.trim(), token_secret: sec.trim() } : {}),
      });
      return out.has_token ? { saved: out, test: await runners.test("modal") } : { saved: out, test: null };
    },
    onSuccess: ({ test }) => {
      setTid("");
      setSec("");
      setDraft({});
      refresh();
      toast(test ? (test.ok ? `Modal: ${test.message}` : test.message) : "Modal settings saved");
    },
  });
  const sweep = useMutation({
    mutationFn: () => runners.sweep("modal"),
    onSuccess: (r) => {
      refresh();
      toast(!r.checked ? (r.error ?? "Couldn't check Modal") : r.terminated.length ? `Ended ${r.terminated.length} leftover sandbox${r.terminated.length === 1 ? "" : "es"}` : "No leftover PaperPath sandboxes on Modal");
    },
  });
  const t = s.last_test;
  const swept = s.last_sweep;
  return (
    <Card role="region" aria-labelledby="modal-h" data-testid="modal-runner">
      <CardHeader
        title={<span id="modal-h">Modal</span>}
        badges={
          s.has_token && t?.ok ? <Pill tone="good">connected{s.workspace ? ` · ${s.workspace}` : ""}</Pill> : s.has_token ? <Pill tone={t && !t.ok ? "bad" : "neutral"}>token saved</Pill> : <Pill>not set up</Pill>
        }
      />
      <p className="text-[13.5px] text-muted">
        Sandboxes billed per second, for exercises (levels 1–2) and experiments. Each run has a hard time limit Modal enforces, so nothing keeps
        billing after it.
      </p>
      {swept && swept.terminated.length > 0 && (
        <Callout tone="warn" title="Leftover sandboxes were ended">
          {swept.terminated.map((x) => x.name).join(", ")}: running with no live run behind it.
        </Callout>
      )}
      {swept && (swept.others?.length ?? 0) > 0 && (
        <Callout tone="info" title="Sandboxes from another PaperPath">
          {swept.others!.length} running sandbox{swept.others!.length === 1 ? " was" : "es were"} started by another PaperPath install on this Modal account. They were left alone.
        </Callout>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Token ID" htmlFor="md-tid">
          <input id="md-tid" type="text" autoComplete="off" spellCheck={false} value={tid} onChange={(e) => setTid(e.target.value)} placeholder={s.has_token ? `${s.token_hint ?? "ak-…"} (saved)` : "ak-…"} data-testid="md-tid" />
        </Field>
        <Field label="Token secret" htmlFor="md-sec">
          <input id="md-sec" type="password" autoComplete="off" value={sec} onChange={(e) => setSec(e.target.value)} placeholder={s.has_token ? "•••••••• (saved)" : "as-…"} data-testid="md-sec" />
        </Field>
      </div>
      <span className="text-[12px] text-muted">Create one at modal.com → Settings → API tokens. Stored in your system keychain; never shown again.</span>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Default GPU" htmlFor="md-gpu">
          <select id="md-gpu" value={v.gpu} onChange={(e) => setDraft({ ...draft, gpu: e.target.value })} data-testid="md-gpu">
            {s.gpus.map((g) => (
              <option key={g.id} value={g.id}>
                {g.name} · {money(g.rate_hr)}/hr
              </option>
            ))}
          </select>
        </Field>
        <Field label="Most a run may cost (USD)" htmlFor="md-budget">
          <input id="md-budget" type="number" min={0.1} step={0.5} value={v.budget} onChange={(e) => setDraft({ ...draft, budget: Number(e.target.value) })} data-testid="md-budget" />
        </Field>
        <Field label="Monthly cap (USD)" htmlFor="md-cap">
          <input id="md-cap" type="number" min={1} step={5} value={v.monthly_cap} onChange={(e) => setDraft({ ...draft, monthly_cap: Number(e.target.value) })} data-testid="md-cap" />
        </Field>
      </div>
      <span className="text-[12px] text-muted">Rates include the sandbox's 2 CPU cores and 8 GiB, from Modal's published prices of {s.rates_as_of}.</span>
      <ErrorText error={save.error ?? sweep.error} />
      <Toolbar>
        <Button size="sm" variant="primary" onClick={() => save.mutate()} disabled={save.isPending || (!tid.trim() && !sec.trim() && Object.keys(draft).length === 0)} data-testid="md-save">
          {save.isPending ? "Testing…" : tid.trim() || sec.trim() ? "Save and test" : "Save"}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => sweep.mutate()} disabled={!s.has_token || sweep.isPending} data-testid="md-sweep">
          {sweep.isPending ? "Checking…" : "Check for leftover sandboxes"}
        </Button>
        {t && (
          <span className={t.ok ? "text-[13px] text-good" : "text-[13px] text-bad"} data-testid="md-test">
            {t.message}
          </span>
        )}
      </Toolbar>
      <span className="text-[12px] text-muted">Only this PaperPath's sandboxes are ended. Ones started by another install on your account are listed, never touched.</span>
    </Card>
  );
}
