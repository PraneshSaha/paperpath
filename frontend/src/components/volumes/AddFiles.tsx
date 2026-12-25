/** Add files to a volume (docs/phases/M9c.md §c.12): picked on this Mac (the Mac's own picker; read where
 * they are) or dropped in the panel (sent from the browser), into a folder of the volume, zips unzipped on
 * the way in. The volume's next version is the last one plus what was added. One drawer, opened from
 * Runs → Volumes and from an experiment's Volumes card. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Toolbar } from "../ui/toolbar";
import { bytes } from "../../lib/impl";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";
import { joinRel, prunedByAdd, volumes, type AddState, type PickItem, type Volume } from "../../lib/volumes";

/** A file dropped in the panel, with where it sits under what was dropped. */
interface Dropped {
  file: File;
  rel: string;
}
type Item = { kind: "picked"; key: string; p: PickItem } | { kind: "dropped"; key: string; name: string; files: Dropped[]; bytes: number; zip: boolean };

const isZip = (name: string) => name.toLowerCase().endsWith(".zip");

/** Every file under a dropped entry (folders walked), skipping Finder's .DS_Store. */
async function walk(entry: FileSystemEntry, prefix = ""): Promise<Dropped[]> {
  if (entry.isFile) {
    const file = await new Promise<File>((ok, bad) => (entry as FileSystemFileEntry).file(ok, bad));
    return entry.name === ".DS_Store" ? [] : [{ file, rel: joinRel(prefix, entry.name) }];
  }
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  const out: Dropped[] = [];
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((ok, bad) => reader.readEntries(ok, bad));
    if (!batch.length) break;
    for (const e of batch) out.push(...(await walk(e, joinRel(prefix, entry.name))));
  }
  return out;
}

export function AddFilesButton({ v, desktop, className }: { v: Volume; desktop: boolean; className?: string }) {
  const [open, setOpen] = useState(false);
  const busy = Boolean(v.writer);
  return (
    <>
      <Button
        size="sm"
        variant="primary"
        onClick={() => setOpen(true)}
        disabled={busy}
        title={busy ? `Wait until ${v.writer} stops writing to it` : undefined}
        className={className}
        data-testid="volume-add"
      >
        Add files…
      </Button>
      {open && <AddFilesDrawer v={v} desktop={desktop} onClose={() => setOpen(false)} />}
    </>
  );
}

export function AddFilesDrawer({ v, desktop, onClose }: { v: Volume; desktop: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const list = useQuery({ queryKey: ["volumes"], queryFn: volumes.list });
  const [items, setItems] = useState<Item[]>([]);
  const [into, setInto] = useState("");
  const [unzip, setUnzip] = useState(true);
  const [over, setOver] = useState(false);
  const [sending, setSending] = useState<{ sent: number; total: number } | null>(null);
  const [live, setLive] = useState<AddState | null>(v.adding?.state === "running" ? v.adding : null);
  const [ended, setEnded] = useState<AddState | null>(null);
  const upload = useRef<string | null>(null);
  const cancelled = useRef(false);
  const next = (v.latest ?? 0) + 1;

  useSSE(
    (e) => {
      if (e.volume_id !== v.id) return;
      const s = { ...(live ?? v.adding ?? {}), ...(e as unknown as Partial<AddState>) } as AddState;
      if (s.state === "running") return setLive(s);
      setLive(null);
      void qc.invalidateQueries({ queryKey: ["volumes"] });
      void qc.invalidateQueries({ queryKey: ["journal"] });
      void volumes.get(v.id).then((fresh) => setEnded(fresh.adding ?? s));
      if (s.state === "done") toast(`Saved as v${s.n} of ${v.name}`);
    },
    ["volumes.add"],
  );

  const pick = useMutation({
    mutationFn: (kind: "files" | "folder") => volumes.pick(kind),
    onSuccess: (r) =>
      setItems((cur) => [...cur, ...r.items.filter((p) => !cur.some((c) => c.kind === "picked" && c.p.path === p.path)).map((p) => ({ kind: "picked" as const, key: p.path, p }))]),
  });

  const save = useMutation({
    mutationFn: async () => {
      const drops = items.filter((i): i is Extract<Item, { kind: "dropped" }> => i.kind === "dropped");
      const uploads: string[] = [];
      if (drops.length) {
        const { upload: id } = await volumes.newUpload(v.id);
        upload.current = id;
        const all = drops.flatMap((d) => d.files);
        const total = all.reduce((a, d) => a + d.file.size, 0);
        let sent = 0;
        setSending({ sent, total });
        for (const d of all) {
          if (cancelled.current) throw new Error("Cancelled");
          await volumes.sendFile(v.id, id, d.rel, d.file);
          sent += d.file.size;
          setSending({ sent, total });
        }
        uploads.push(id);
      }
      return volumes.add(v.id, { paths: items.flatMap((i) => (i.kind === "picked" ? [i.p.path] : [])), uploads, into: into.trim(), unzip });
    },
    onSuccess: (s) => {
      upload.current = null;
      setSending(null);
      setLive(s);
    },
    onError: () => {
      setSending(null);
      void dropUpload();
    },
  });
  const stop = useMutation({ mutationFn: () => volumes.stopAdd(v.id) });

  const dropUpload = async () => {
    const id = upload.current;
    upload.current = null;
    if (id) await volumes.dropUpload(v.id, id).catch(() => undefined);
  };
  // closing while files are still being sent drops them (nothing half-sent is kept); a running add keeps going
  const close = () => {
    if (sending) {
      cancelled.current = true;
      void dropUpload();
    }
    onClose();
  };
  useEffect(
    () => () => {
      if (upload.current) void volumes.dropUpload(v.id, upload.current).catch(() => undefined);
    },
    [v.id],
  );

  const onDrop = async (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    const entries = [...e.dataTransfer.items].map((x) => x.webkitGetAsEntry?.()).filter((x): x is FileSystemEntry => Boolean(x));
    const got: Item[] = [];
    if (entries.length) {
      for (const en of entries) {
        const files = await walk(en);
        if (files.length) got.push({ kind: "dropped", key: `drop:${en.name}:${Date.now()}`, name: en.name, files, bytes: files.reduce((a, f) => a + f.file.size, 0), zip: en.isFile && isZip(en.name) });
      }
    } else {
      for (const f of [...e.dataTransfer.files]) got.push({ kind: "dropped", key: `drop:${f.name}:${Date.now()}`, name: f.name, files: [{ file: f, rel: f.name }], bytes: f.size, zip: isZip(f.name) });
    }
    setItems((cur) => [...cur, ...got]);
  };

  // the summary
  const zipItems = items.filter((i) => (i.kind === "picked" ? Boolean(i.p.zip) : i.zip));
  const added = items.reduce(
    (a, i) => {
      if (i.kind === "picked") {
        const z = unzip && i.p.zip;
        return { files: a.files + (z ? z.files : i.p.files), bytes: a.bytes + (z ? z.bytes : i.p.bytes) };
      }
      return { files: a.files + i.files.length, bytes: a.bytes + i.bytes };
    },
    { files: 0, bytes: 0 },
  );
  const tops = new Set(v.top.map((t) => t.name.replace(/\/$/, "")));
  const landing = items.map((i) => {
    if (into.trim()) return into.trim().split("/")[0];
    if (i.kind === "picked") return unzip && i.p.zip ? i.p.zip.folder : i.p.name;
    return i.name;
  });
  const clash = landing.some((n) => tops.has(n));
  const refused = items.reduce((a, i) => a + (i.kind === "picked" ? i.p.refused_count : 0), 0);
  const refusedNames = items.flatMap((i) => (i.kind === "picked" ? i.p.refused : [])).slice(0, 5);
  const encrypted = unzip && items.some((i) => i.kind === "picked" && i.p.zip?.encrypted);
  const pruned = prunedByAdd(v);
  const used = list.data?.bytes ?? 0;
  const quota = list.data?.quota ?? 0;

  const running = live;
  const phase: "pick" | "sending" | "adding" | "ended" = sending ? "sending" : running ? "adding" : ended ? "ended" : "pick";
  const pct = running ? Math.round((100 * running.done) / Math.max(1, running.total)) : sending ? Math.round((100 * sending.sent) / Math.max(1, sending.total)) : 100;

  return (
    <Drawer
      open
      onOpenChange={(o) => !o && close()}
      title={
        <>
          Add files to <span className="font-mono">{v.name}</span>
        </>
      }
      description={`The new version is v${v.latest ?? 0} plus what you add. v${v.latest ?? 0} stays as it is.`}
      footer={
        <Toolbar className="justify-end">
          {phase === "pick" && (
            <>
              <Button variant="ghost" onClick={close}>
                Cancel
              </Button>
              <Button variant="primary" onClick={() => save.mutate()} disabled={!items.length || save.isPending || encrypted} data-testid="add-save">
                Save as v{next}
              </Button>
            </>
          )}
          {phase === "sending" && (
            <Button variant="ghost" onClick={close}>
              Cancel
            </Button>
          )}
          {phase === "adding" && (
            <>
              <Button variant="ghost" onClick={() => stop.mutate()} disabled={stop.isPending} data-testid="add-stop">
                Stop
              </Button>
              <Button onClick={onClose} data-testid="add-close">
                Close
              </Button>
            </>
          )}
          {phase === "ended" && (
            <Button variant="primary" onClick={onClose} data-testid="add-done">
              Done
            </Button>
          )}
        </Toolbar>
      }
    >
      {phase === "pick" ? (
        <>
          <div
            className={cn("flex flex-col items-center gap-2 rounded-[var(--radius-card)] border-[1.5px] border-dashed border-line p-4 text-center text-[13px] text-muted", over && "border-accent bg-accent-weak text-accent")}
            onDragOver={(e) => {
              if (e.dataTransfer.types.includes("Files")) {
                e.preventDefault();
                setOver(true);
              }
            }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => void onDrop(e)}
            data-testid="add-drop"
          >
            {desktop && (
              <Toolbar className="justify-center">
                <Button onClick={() => pick.mutate("files")} disabled={pick.isPending} data-testid="add-pick-files">
                  Choose files…
                </Button>
                <Button onClick={() => pick.mutate("folder")} disabled={pick.isPending} data-testid="add-pick-folder">
                  Choose a folder…
                </Button>
              </Toolbar>
            )}
            <span>{desktop ? "or drop files here" : "Drop files or folders here"}</span>
            {desktop && <span className="text-[12px]">Picked files are read where they are on your Mac; dropped ones are sent from the browser.</span>}
          </div>
          <ErrorText error={pick.error} />
          {items.length > 0 && (
            <ul className="m-0 flex list-none flex-col rounded-[var(--radius-control)] border border-line p-0" aria-label="To add" data-testid="add-items">
              {items.map((i) => (
                <li key={i.key} className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-2 border-b border-line py-1 pl-2.5 pr-1 font-mono text-[12.5px] last:border-b-0">
                  <span className="truncate" title={i.kind === "picked" ? i.p.path : i.name}>
                    {i.kind === "picked" ? i.p.display : `${i.name} (dropped)`}
                  </span>
                  <span className="whitespace-nowrap font-sans text-[12px] text-muted">
                    {(i.kind === "picked" ? i.p.files : i.files.length) > 1 ? `${i.kind === "picked" ? i.p.files : i.files.length} files · ` : ""}
                    {bytes(i.kind === "picked" ? i.p.bytes : i.bytes)}
                  </span>
                  <Button size="sm" variant="ghost" aria-label={`Remove ${i.kind === "picked" ? i.p.name : i.name}`} onClick={() => setItems((cur) => cur.filter((x) => x.key !== i.key))}>
                    <X size={13} aria-hidden />
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <Field label="Put them in" htmlFor="add-into" hint={`A folder inside the volume; empty puts them at the top of ${v.name}.`}>
            <input id="add-into" value={into} onChange={(e) => setInto(e.target.value)} placeholder={`the top of ${v.name}`} className="font-mono" maxLength={200} data-testid="add-into" />
          </Field>
          {zipItems.length > 0 && (
            <label className="flex items-start gap-2 text-[13px]">
              <input type="checkbox" checked={unzip} onChange={(e) => setUnzip(e.target.checked)} className="mt-0.5" data-testid="add-unzip" />
              <span>
                Unzip <code>.zip</code> files as they go in <span className="text-muted">(the zip itself isn't kept)</span>
              </span>
            </label>
          )}
          {encrypted && <Callout tone="warn">A zip you picked is password-protected: unzip it yourself and add the folder, or untick Unzip.</Callout>}
          {items.length > 0 && (
            <div className="flex flex-col gap-1 rounded-[var(--radius-control)] bg-surface-2 px-3 py-2.5 text-[13px]" data-testid="add-summary">
              <b>
                v{next} will be v{v.latest ?? 0} plus {added.files} file{added.files === 1 ? "" : "s"} ({bytes(added.bytes)})
              </b>
              <span className="text-muted">
                {bytes(v.bytes)} → {bytes(v.bytes + added.bytes)}
                {quota ? ` · ${bytes(used + added.bytes)} of the ${bytes(quota)} you set aside` : ""}
              </span>
              {quota > 0 && used + added.bytes > quota && <span className="text-warn">That's over the space you set aside; it's still added.</span>}
              {clash && <span className="text-warn">Some names match files already there: the new ones replace them in v{next}. v{v.latest} keeps the old ones.</span>}
              {refused > 0 && (
                <span className="text-warn" data-testid="add-refused">
                  {refused} name{refused === 1 ? "" : "s"} can't be kept in a volume and will be left out: {refusedNames.join(", ")}
                  {refused > refusedNames.length ? "…" : ""}
                </span>
              )}
              {pruned.length > 0 && (
                <span className="text-muted" data-testid="add-prune">
                  {v.name} keeps its newest {v.keep_versions} version{v.keep_versions === 1 ? "" : "s"}, so {pruned.map((n) => `v${n}`).join(", ")} will be removed. Pin a version to keep it.
                </span>
              )}
            </div>
          )}
          <ErrorText error={save.error} />
        </>
      ) : phase === "ended" && ended ? (
        <div className="flex flex-col gap-2 rounded-[var(--radius-control)] bg-surface-2 px-3 py-2.5 text-[13px]" data-testid="add-ended">
          <b>{ended.state === "done" ? `Saved as v${ended.n}` : ended.state === "stopped" ? "Stopped" : "Not added"}</b>
          {ended.message && <span className="text-muted">{ended.message}</span>}
          {ended.state === "done" && ended.dropped.length > 0 && <span className="text-muted">Removed {ended.dropped.map((n) => `v${n}`).join(", ")} to keep the newest {v.keep_versions}.</span>}
          {ended.refused_count > 0 && (
            <span className="text-warn">
              Left out {ended.refused_count} name{ended.refused_count === 1 ? "" : "s"}: {ended.refused.slice(0, 5).join(", ")}
              {ended.refused_count > 5 ? "…" : ""}
            </span>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-2 rounded-[var(--radius-control)] bg-surface-2 px-3 py-2.5 text-[13px]" data-testid="add-progress">
          <b>{phase === "sending" ? "Sending the dropped files…" : `Saving as v${running?.from != null ? running.from + 1 : next}`}</b>
          <div className="h-1.5 overflow-hidden rounded bg-line" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
            <div className="h-full bg-accent transition-[width]" style={{ width: `${pct}%` }} />
          </div>
          <span className="text-[12.5px] text-muted">
            {phase === "sending"
              ? `${bytes(sending?.sent)} of ${bytes(sending?.total)}. Closing drops what was sent.`
              : `${running?.phase === "checking" ? "Checking files" : running?.phase === "saving" ? "Saving" : "Copying"}… ${pct}%. You can close this; it keeps going.`}
          </span>
          <ErrorText error={stop.error} />
        </div>
      )}
    </Drawer>
  );
}
