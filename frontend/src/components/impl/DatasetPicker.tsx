/** Level 3's subset picker: samples, classes, split, seed; the estimate; Download as the confirmation; Attach
 * folder for gated sets (docs/phases/M5.md §1.6). Inline while the level waits for data, a drawer after. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { bytes, impl, useLiveLog, type Level, type SubsetChoice } from "../../lib/impl";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { BusyPill } from "../ui/pill";

export function DatasetPicker({ lv, inline, open, onOpenChange }: { lv: Level; inline?: boolean; open?: boolean; onOpenChange?: (v: boolean) => void }) {
  const body = <PickerBody lv={lv} onDone={() => onOpenChange?.(false)} />;
  if (inline) return body;
  return (
    <Drawer open={Boolean(open)} onOpenChange={(v) => onOpenChange?.(v)} title="Dataset subset" description="Train on a small, reproducible slice of the paper's dataset.">
      {body}
    </Drawer>
  );
}

function PickerBody({ lv, onDone }: { lv: Level; onDone: () => void }) {
  const qc = useQueryClient();
  const cat = useQuery({ queryKey: ["impl", "datasets"], queryFn: impl.datasets, staleTime: Infinity });
  const suggested = lv.dataset?.entry?.name ?? lv.dataset?.name ?? "";
  const [c, setC] = useState<SubsetChoice>(() => ({
    name: lv.subset ? suggested : suggested,
    split: lv.subset?.split ?? "train",
    n: lv.subset?.n ?? lv.dataset?.suggested_samples ?? 500,
    classes: lv.subset?.classes ?? [],
    seed: lv.subset?.seed ?? 0,
  }));
  const [folder, setFolder] = useState("");
  const entry = cat.data?.datasets.find((d) => d.name === c.name) ?? null;
  const est = useQuery({
    queryKey: ["impl", "estimate", c],
    queryFn: () => impl.estimate(c),
    enabled: Boolean(entry),
  });
  const [log, setLog] = useLiveLog({ data: lv.id });
  const [status, setStatus] = useState<string | null>(null);
  const go = useMutation({
    mutationFn: () => (entry?.gated ? impl.attach(lv.id, { ...c, folder }) : impl.chooseSubset(lv.id, c)),
    onSuccess: () => {
      setLog([]);
      setStatus("preparing");
    },
  });
  // impl.changed / impl.data refresh the level; once its subset matches, we're done
  useEffect(() => {
    if (status === "preparing" && lv.subset && lv.subset.n === est.data?.params.n && lv.subset.seed === c.seed) {
      setStatus(null);
      onDone();
    }
  }, [lv.subset, status, est.data, c.seed, onDone]);
  useEffect(() => {
    if (status === "preparing") void qc.invalidateQueries({ queryKey: ["impl", "level", lv.id] });
  }, [log.length, status, qc, lv.id]);

  const total = entry?.samples[c.split] ?? 0;
  return (
    <div className="flex flex-col gap-3" data-testid="dataset-picker">
      <Field label="Dataset" htmlFor="ds-name" hint={lv.dataset?.reported_in ? `The paper reports ${suggested} (${lv.dataset.reported_in}).` : undefined}>
        <select id="ds-name" value={c.name} onChange={(e) => setC({ ...c, name: e.target.value, classes: [], split: "train" })} data-testid="ds-name">
          {!entry && <option value={c.name}>{c.name || "Choose…"}</option>}
          {cat.data?.datasets.map((d) => (
            <option key={d.name} value={d.name}>
              {d.name}
              {d.gated ? " (attach a folder)" : ""}
            </option>
          ))}
        </select>
      </Field>
      {entry && (
        <>
          <div className="grid grid-cols-2 gap-3 max-[480px]:grid-cols-1">
            <Field label="Split" htmlFor="ds-split">
              <select id="ds-split" value={c.split} onChange={(e) => setC({ ...c, split: e.target.value })}>
                {Object.keys(entry.samples).map((s) => (
                  <option key={s} value={s}>
                    {s} ({entry.samples[s].toLocaleString()})
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Samples" htmlFor="ds-n" hint={total ? `${((c.n / total) * 100).toFixed(c.n / total < 0.01 ? 2 : 1)}% of the split` : undefined}>
              <input id="ds-n" type="number" min={1} max={total || undefined} value={c.n} onChange={(e) => setC({ ...c, n: Math.max(1, Number(e.target.value) || 1) })} data-testid="ds-n" />
            </Field>
            <Field label="Seed" htmlFor="ds-seed" hint="The same seed picks the same samples.">
              <input id="ds-seed" type="number" min={0} value={c.seed} onChange={(e) => setC({ ...c, seed: Math.max(0, Number(e.target.value) || 0) })} />
            </Field>
          </div>
          {entry.classes.length > 0 && entry.classes.length <= 30 && (
            <fieldset className="flex flex-col gap-1.5">
              <legend className="mb-1 text-[13px] font-medium">Classes (none ticked = all)</legend>
              <div className="flex flex-wrap gap-x-3 gap-y-1">
                {entry.classes.map((k) => (
                  <label key={k} className="flex items-center gap-1.5 text-[13px]">
                    <input
                      type="checkbox"
                      checked={c.classes.includes(k)}
                      onChange={() => setC({ ...c, classes: c.classes.includes(k) ? c.classes.filter((x) => x !== k) : [...c.classes, k] })}
                    />
                    {k}
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          {entry.gated ? (
            <>
              <Callout tone="warn" title="Download it yourself">
                {entry.licence}
              </Callout>
              <Field label="Folder" htmlFor="ds-folder" hint="The full path to the folder you downloaded. PaperPath only reads it.">
                <input id="ds-folder" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="/Users/you/data/imagenet" data-testid="ds-folder" />
              </Field>
            </>
          ) : (
            <p className="text-[12.5px] text-muted">Licence: {entry.licence}</p>
          )}
          {est.data && (
            <div className="estimate" data-testid="ds-estimate">
              <div>
                <span className="text-muted">Download</span> <b>{est.data.download_bytes ? bytes(est.data.download_bytes) : "nothing"}</b>
              </div>
              <div>
                <span className="text-muted">Subset uses</span> <b>{bytes(est.data.subset_bytes)}</b> ({(est.data.fraction * 100).toFixed(2)}%)
              </div>
              <div className="text-[12.5px] text-muted">{est.data.note}</div>
            </div>
          )}
          <ErrorText error={est.error} />
          <div className="flex flex-wrap items-center gap-2">
            {status === "preparing" ? (
              <>
                <BusyPill>Preparing the subset…</BusyPill>
                <Button size="sm" variant="danger" onClick={() => void impl.stopData(lv.id)}>
                  Stop
                </Button>
              </>
            ) : (
              <Button variant="primary" onClick={() => go.mutate()} disabled={go.isPending || (entry.gated && !folder.trim())} data-testid="ds-go">
                {entry.gated ? "Attach folder" : est.data?.download_bytes ? `Download ${bytes(est.data.download_bytes)} and use this subset` : "Use this subset"}
              </Button>
            )}
          </div>
          <ErrorText error={go.error} />
          {log.length > 0 && (
            <pre className="console max-h-[180px] overflow-auto" data-testid="ds-log">
              {log.slice(-100).join("\n")}
            </pre>
          )}
        </>
      )}
    </div>
  );
}
