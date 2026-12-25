/** Volumes on an experiment (docs/phases/M9c.md §c.2, §c.7): the volumes its runs attach (read-only or
 * read-write), and on each run how their sync went, with Continue from and Keep outputs as a volume. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { X } from "lucide-react";
import { useState } from "react";
import { useToast } from "../toast";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Card, CardHeader } from "../ui/card";
import { ErrorText, Field } from "../ui/field";
import { Menu, MenuItem } from "../ui/menu";
import { Toolbar } from "../ui/toolbar";
import { bytes } from "../../lib/impl";
import type { ContinueFrom, ExpRun, Experiment } from "../../lib/journal";
import { cn } from "../../lib/utils";
import { MODE_LABEL, syncText, volumes, type Attachment, type VolumeMode } from "../../lib/volumes";
import { AddFilesButton } from "./AddFiles";

const MODES = [
  { value: "ro" as const, label: MODE_LABEL.ro },
  { value: "rw" as const, label: MODE_LABEL.rw },
];

/** Which volumes an experiment attaches, saved (one place for the card and the workspace pane's + Attach). */
export function useExperimentVolumes(e: Experiment, onWarning?: (w: string | null) => void) {
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: (vols: { volume_id: string; mode: VolumeMode }[]) => volumes.setExperiment(e.id, vols),
    onSuccess: (r) => {
      onWarning?.(r.warning);
      void qc.invalidateQueries({ queryKey: ["journal", "experiment", e.id] });
    },
  });
  const cur = e.volumes.map((v) => ({ volume_id: v.volume_id, mode: v.mode }));
  return { save, cur };
}

/** "+ Attach…": the volumes not attached yet, each attached read-only when picked. */
export function AttachVolumeMenu({ e, trigger, onWarning, testId = "volume-attach" }: { e: Experiment; trigger: string; onWarning?: (w: string | null) => void; testId?: string }) {
  const all = useQuery({ queryKey: ["volumes"], queryFn: volumes.list });
  const { save, cur } = useExperimentVolumes(e, onWarning);
  const free = (all.data?.volumes ?? []).filter((v) => !e.volumes.some((x) => x.volume_id === v.id));
  return (
    <>
      <Menu label="Attach a volume" width={280} trigger={trigger} buttonProps={{ size: "sm", variant: "ghost", disabled: save.isPending, "data-testid": testId } as never}>
        {(close) => (
          <>
            {free.map((v) => (
              <MenuItem
                key={v.id}
                hint={bytes(v.bytes)}
                onSelect={() => {
                  close();
                  save.mutate([...cur, { volume_id: v.id, mode: "ro" }]);
                }}
              >
                {v.name}
              </MenuItem>
            ))}
            {free.length === 0 && <span className="px-2.5 py-1.5 text-[12.5px] text-muted">{all.data?.volumes.length ? "All your volumes are attached." : "No volumes yet."}</span>}
            <div className="mt-1 border-t border-line pt-1.5 text-[12px] text-muted">
              <Link to="/runs/volumes" className="text-accent hover:underline">
                Manage volumes
              </Link>
            </div>
          </>
        )}
      </Menu>
      <ErrorText error={save.error} />
    </>
  );
}

export function ExperimentVolumes({ e }: { e: Experiment }) {
  const all = useQuery({ queryKey: ["volumes"], queryFn: volumes.list });
  const [warning, setWarning] = useState<string | null>(null);
  const { save, cur } = useExperimentVolumes(e, setWarning);
  return (
    <Card className="min-w-0 gap-2" data-testid="experiment-volumes">
      <CardHeader title={<h2>Volumes</h2>} actions={<AttachVolumeMenu e={e} trigger="+ Attach…" onWarning={setWarning} />} />
      {e.volumes.length === 0 ? (
        <p className="m-0 text-[13px] text-muted">None. Attach a volume to give runs data, weights or checkpoints that outlive a run.</p>
      ) : (
        <div className="flex flex-col">
          {e.volumes.map((v) => {
            const full = all.data?.volumes.find((x) => x.id === v.volume_id);
            return (
              <div key={v.volume_id} className="flex flex-col gap-1 border-t border-line py-2 first:border-t-0" data-testid="attached-volume">
                <div className="flex items-center gap-2">
                  <b className="min-w-0 flex-1 truncate font-mono text-[13px]" title={v.name}>
                    {v.name}
                  </b>
                  <Button size="sm" variant="ghost" aria-label={`Detach ${v.name}`} title="Detach" onClick={() => save.mutate(cur.filter((x) => x.volume_id !== v.volume_id))} data-testid="volume-detach">
                    <X size={13} aria-hidden />
                  </Button>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Segmented label={`${v.name} access`} value={v.mode} options={MODES} onChange={(m) => save.mutate(cur.map((x) => (x.volume_id === v.volume_id ? { ...x, mode: m } : x)))} />
                  {full && <AddFilesButton v={full} desktop={Boolean(all.data?.desktop)} />}
                </div>
                <span className="text-[12.5px] text-muted" data-testid="attached-volume-line">
                  {v.latest != null ? `v${v.latest} · ` : ""}
                  {v.files} file{v.files === 1 ? "" : "s"} · {bytes(v.bytes)} · <code>{v.env_name}</code>
                  {v.writer ? ` · being written by ${v.writer}` : ""}
                </span>
                <span className="text-[12.5px] text-muted">{v.mode === "rw" ? "Changes sync back while a run goes and when it ends; a new version each run." : "A fixed version; runs can't change it. Files you add make a new version the next run gets."}</span>
              </div>
            );
          })}
        </div>
      )}
      <span className="text-[12px] text-muted">
        Only one run writes to a volume at a time. Save checkpoints as <code>name.tmp</code> then rename, or end a checkpoint folder with a <code>.complete</code> file, so a half-written one is never picked.
      </span>
      {warning && <Callout tone="warn">{warning}</Callout>}
      <ErrorText error={save.error} />
    </Card>
  );
}

/** A run's volume lines; on an ended run, Continue from (its read-write volume's newest version) and Keep
 * outputs as a volume. */
export function RunVolumes({ run, live, onContinue }: { run: ExpRun; live: boolean; onContinue?: (c: ContinueFrom) => void }) {
  const atts = run.volumes ?? [];
  const rw = atts.find((a) => a.mode === "rw" && a.sync_state !== "failed");
  return (
    <div className="flex basis-full flex-col gap-1" data-testid="run-volumes">
      {atts.map((a) => (
        <span key={a.id} className="flex items-baseline gap-1.5 text-[12.5px]" data-testid="run-volume-line">
          <i className={cn("inline-block size-2 shrink-0 rounded-full", dotTone(a, live))} aria-hidden />
          <b className="font-mono">{a.name}</b>
          <span className="text-muted">{syncText(a, live)}</span>
        </span>
      ))}
      {!live && (
        <span className="flex flex-wrap gap-1.5">
          {rw && onContinue && (
            <Button size="sm" variant="ghost" onClick={() => onContinue({ volume_id: rw.volume_id, version: rw.version_out ?? rw.version_in, name: rw.name })} data-testid="run-continue">
              Continue from {rw.name} v{rw.version_out ?? rw.version_in}
            </Button>
          )}
          {run.status === "succeeded" && <KeepOutputs run={run} />}
        </span>
      )}
    </div>
  );
}

function dotTone(a: Attachment, live: boolean): string {
  if (a.sync_state === "failed") return "bg-bad";
  if (a.sync_state === "partial") return "bg-warn";
  if (live && a.mode === "rw") return "animate-pulse bg-accent";
  return "bg-good";
}

function KeepOutputs({ run }: { run: ExpRun }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [name, setName] = useState<string | null>(null);
  const keep = useMutation({
    mutationFn: (n: string) => volumes.create(n, run.id),
    onSuccess: (v) => {
      setName(null);
      void qc.invalidateQueries({ queryKey: ["volumes"] });
      toast(`Kept the run's outputs as ${v.name} (${bytes(v.bytes)})`);
    },
  });
  if (name == null)
    return (
      <Button size="sm" variant="ghost" onClick={() => setName(`run-${run.id.slice(-6)}-outputs`)} data-testid="run-keep-outputs">
        Keep outputs as a volume…
      </Button>
    );
  return (
    <form
      className="flex basis-full flex-col gap-1.5"
      onSubmit={(x) => {
        x.preventDefault();
        if (name.trim()) keep.mutate(name.trim());
      }}
    >
      <Field label="Volume name" htmlFor={`keep-${run.id}`}>
        <input id={`keep-${run.id}`} value={name} onChange={(x) => setName(x.target.value)} maxLength={40} className="font-mono" autoFocus data-testid="keep-name" />
      </Field>
      <Toolbar>
        <Button type="submit" size="sm" variant="primary" disabled={!name.trim() || keep.isPending} data-testid="keep-save">
          Keep as a volume
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setName(null)}>
          Cancel
        </Button>
      </Toolbar>
      <ErrorText error={keep.error} />
    </form>
  );
}
