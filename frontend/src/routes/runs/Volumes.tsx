/** Runs → Volumes (docs/phases/M9c.md §c.7): named folders on this Mac that runs attach, their versions,
 * the newest complete checkpoint, how many run-end versions to keep, and removing one. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { AddFilesButton } from "../../components/volumes/AddFiles";
import { EmptyState } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader, Label } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { Page } from "../../components/ui/page";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { TabNav } from "../../components/ui/tabs";
import { Toolbar } from "../../components/ui/toolbar";
import { useToast } from "../../components/toast";
import { bytes } from "../../lib/impl";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";
import { ago, KEEP_VERSIONS, versionWhat, volumes, type Volume } from "../../lib/volumes";
import { RUNS_TABS } from "./Runs";

export function VolumesPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["volumes"], queryFn: volumes.list });
  useSSE(() => void qc.invalidateQueries({ queryKey: ["volumes"] }), ["volumes.changed", "journal.changed", "impl.changed"]);
  const [sel, setSel] = useState<string | null>(null);
  const list = q.data?.volumes ?? [];
  const v = list.find((x) => x.id === sel) ?? list[0];
  return (
    <Page title="Runs" subtitle="Exercise and experiment runs, on every runner. Remote runs keep going when you close PaperPath.">
      <TabNav tabs={RUNS_TABS} label="Runs" />
      <p className="m-0 text-[13px] text-muted" data-testid="volumes-intro">
        Named folders on this Mac. Attach them to an experiment's runs; read-write ones sync back while a run goes and when it ends, as a new version.
        {q.data ? ` ${bytes(q.data.bytes)} of the ${bytes(q.data.quota)} you set aside.` : ""}
      </p>
      <QueryState pending={q.isPending} error={q.error}>
        <div className="grid items-start gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
          <Card className="min-w-0" data-testid="volumes-list">
            <NewVolume onMade={setSel} />
            {list.length === 0 ? (
              <EmptyState title="No volumes yet">Make one here, or keep a finished run's outputs as one from its experiment.</EmptyState>
            ) : (
              <div className="flex flex-col">
                {list.map((x) => (
                  <button
                    key={x.id}
                    type="button"
                    onClick={() => setSel(x.id)}
                    aria-pressed={x.id === v?.id}
                    className={cn("grid grid-cols-[minmax(0,1fr)_auto] gap-x-2.5 gap-y-0.5 rounded-md border-t border-line px-2 py-2.5 text-left first:border-t-0", x.id === v?.id && "bg-accent-weak")}
                    data-testid="volume-row"
                  >
                    <b className="truncate font-mono text-[13.5px]">{x.name}</b>
                    <span className="tabular-nums text-[13px] text-muted">{bytes(x.bytes)}</span>
                    <span className="col-span-2 text-[12.5px] text-muted">
                      {x.files} file{x.files === 1 ? "" : "s"} · {x.versions.length} version{x.versions.length === 1 ? "" : "s"}
                      {x.last_used ? ` · last used ${ago(x.last_used.at)}` : " · not used yet"}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </Card>
          {v && <VolumeDetail key={v.id} v={v} desktop={Boolean(q.data?.desktop)} />}
        </div>
      </QueryState>
    </Page>
  );
}

function NewVolume({ onMade }: { onMade: (id: string) => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [name, setName] = useState<string | null>(null);
  const make = useMutation({
    mutationFn: (n: string) => volumes.create(n),
    onSuccess: (v) => {
      setName(null);
      onMade(v.id);
      void qc.invalidateQueries({ queryKey: ["volumes"] });
      toast(`Made ${v.name}: empty, version 1`);
    },
  });
  if (name == null)
    return (
      <CardHeader
        title={<h2>Volumes</h2>}
        actions={
          <Button size="sm" variant="primary" onClick={() => setName("")} data-testid="volume-new">
            New volume
          </Button>
        }
      />
    );
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(x) => {
        x.preventDefault();
        if (name.trim()) make.mutate(name.trim());
      }}
    >
      <Field label="New volume" htmlFor="vol-name" hint="Lowercase letters, digits and dashes. Your code reads its folder from an environment variable named after it.">
        <input id="vol-name" value={name} onChange={(x) => setName(x.target.value)} maxLength={40} autoFocus className="font-mono" data-testid="volume-name" />
      </Field>
      <Toolbar>
        <Button type="submit" size="sm" variant="primary" disabled={!name.trim() || make.isPending} data-testid="volume-create">
          Create empty
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setName(null)}>
          Cancel
        </Button>
      </Toolbar>
      <ErrorText error={make.error} />
    </form>
  );
}

function VolumeDetail({ v, desktop }: { v: Volume; desktop: boolean }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const done = () => void qc.invalidateQueries({ queryKey: ["volumes"] });
  const save = useMutation({ mutationFn: (b: Parameters<typeof volumes.update>[1]) => volumes.update(v.id, b), onSuccess: done });
  const [glob, setGlob] = useState(v.checkpoint_glob ?? "");
  useEffect(() => setGlob(v.checkpoint_glob ?? ""), [v.checkpoint_glob]);
  const [removing, setRemoving] = useState(false);
  const reveal = useMutation({
    mutationFn: () => volumes.reveal(v.id),
    onSuccess: () => toast(`Opened v${v.latest} of ${v.name} in Finder. It's a saved version, so it's locked: add files here instead.`),
  });
  const remove = useMutation({
    mutationFn: () => volumes.remove(v.id),
    onSuccess: () => {
      done();
      toast(`Removed ${v.name}`);
    },
  });
  return (
    <Card className="min-w-0" data-testid="volume-detail">
      <CardHeader title={<h2 className="font-mono">{v.name}</h2>} badges={<Pill>{bytes(v.bytes)}</Pill>} actions={v.writer ? <Pill tone="acc">being written by {v.writer}</Pill> : undefined} />
      <div className="flex flex-wrap items-center gap-1.5">
        <AddFilesButton v={v} desktop={desktop} />
        {desktop && (
          <Button size="sm" onClick={() => reveal.mutate()} disabled={reveal.isPending || v.latest == null} data-testid="volume-reveal">
            Show in Finder
          </Button>
        )}
        {v.writer && <span className="text-[12.5px] text-muted">Adding waits until {v.writer} stops writing to it.</span>}
        {v.adding?.state === "running" && <Pill tone="acc">adding files…</Pill>}
      </div>
      <ErrorText error={reveal.error} />
      <span className="text-[13px] text-muted" data-testid="volume-env">
        In your code: <code>os.environ["{v.env_name}"]</code>
      </span>
      <Label>Versions</Label>
      <div className="flex flex-col" data-testid="volume-versions">
        {v.versions.map((x) => (
          <div key={x.n} className="grid grid-cols-[46px_minmax(0,1fr)_auto] items-baseline gap-x-2.5 gap-y-0.5 border-t border-line py-2 first:border-t-0">
            <span className="font-mono text-[13px] font-semibold">v{x.n}</span>
            <span className="text-[13.5px]">{versionWhat(x)}</span>
            <span className="tabular-nums text-[12.5px] text-muted">{bytes(x.bytes)}</span>
            <span className="col-start-2 col-end-4 flex flex-wrap items-center gap-1.5 text-[12.5px] text-muted">
              {new Date(x.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · {x.files} file{x.files === 1 ? "" : "s"}
              {x.held && <Pill>kept: a run reads it</Pill>}
              {x.state === "remote_only" && <Pill tone="warn">not downloaded yet</Pill>}
              <Button size="sm" variant="ghost" onClick={() => save.mutate({ pin: { n: x.n, on: !x.pinned } })} disabled={save.isPending} aria-pressed={x.pinned} data-testid="volume-pin">
                {x.pinned ? "Pinned: never pruned" : "Pin"}
              </Button>
            </span>
          </div>
        ))}
      </div>
      {v.latest != null && (
        <>
          <Label>Files in v{v.latest}</Label>
          {v.top.length ? (
            <ul className="m-0 flex list-none flex-col rounded-[var(--radius-control)] bg-surface-2 px-2.5 py-2 font-mono text-[12.5px]" data-testid="volume-files">
              {v.top.map((f) => (
                <li key={f.name} className="flex justify-between gap-3">
                  <span className="truncate">{f.name}</span>
                  <span className="tabular-nums text-muted">
                    {f.files > 1 ? `${f.files} files · ` : ""}
                    {bytes(f.bytes)}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="m-0 text-[13px] text-muted">Empty.</p>
          )}
          <span className="text-[13px]" data-testid="volume-checkpoint">
            {v.checkpoint ? (
              <>
                Newest complete checkpoint: <code>{v.checkpoint}</code> (what Continue from resumes)
              </>
            ) : (
              <span className="text-muted">No complete checkpoint in it yet.</span>
            )}
          </span>
        </>
      )}
      <div className="flex flex-wrap items-end gap-2.5">
        <Field label="Keep run-end versions" htmlFor="vol-keep" className="min-w-[130px]">
          <select id="vol-keep" value={v.keep_versions} onChange={(x) => save.mutate({ keep_versions: Number(x.target.value) })} data-testid="volume-keep">
            {[...new Set([...KEEP_VERSIONS, v.keep_versions])].sort((a, b) => a - b).map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Checkpoint pattern" htmlFor="vol-glob" hint="File names, | between them. checkpoint-*/ folders count when they hold a .complete file." className="min-w-[200px] flex-1">
          <input
            id="vol-glob"
            value={glob}
            placeholder="*.pt|*.pth|*.ckpt|*.safetensors"
            onChange={(x) => setGlob(x.target.value)}
            onBlur={() => glob !== (v.checkpoint_glob ?? "") && save.mutate({ checkpoint_glob: glob.trim() || null })}
            className="font-mono"
            maxLength={200}
            data-testid="volume-glob"
          />
        </Field>
      </div>
      <ErrorText error={save.error} />
      {removing ? (
        <Callout tone="bad" title={`Remove ${v.name}?`}>
          <span className="flex flex-col gap-2">
            All {v.versions.length} version{v.versions.length === 1 ? "" : "s"} ({bytes(v.versions.reduce((a, x) => a + x.bytes, 0))} at most) are deleted from this Mac. This can't be undone.
            <Toolbar>
              <Button size="sm" variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending} data-testid="volume-remove-confirm">
                Remove
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setRemoving(false)}>
                Cancel
              </Button>
            </Toolbar>
            <ErrorText error={remove.error} />
          </span>
        </Callout>
      ) : (
        <Toolbar>
          <Button size="sm" variant="ghost" onClick={() => setRemoving(true)} data-testid="volume-remove">
            Remove volume…
          </Button>
        </Toolbar>
      )}
    </Card>
  );
}
