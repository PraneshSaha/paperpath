/** Preferences → Compute: SSH hosts and RunPod (docs/phases/M6.md §1.1–1.3). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { Toolbar } from "../../components/ui/toolbar";
import { money, runners, type Runner, type RunpodSettings, type SshIn } from "../../lib/runners";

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
                {opts.map((g) => (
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
