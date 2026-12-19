/** The one machine picker (docs/phases/M9a.md §9.10.2), used by the Start experiment drawer, the Run card's
 * Change, the paid-run confirmation and Compute's defaults. Modal: GPU, CPU cores and memory (limits), with
 * the price split into the GPU and the rest. RunPod: a GPU pod (cloud, count, GPU) or a CPU pod (type,
 * vCPUs). Every number comes from the server (`/runners/{provider}/quote`, or the estimate it is given). */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  money,
  runners,
  type CpuType,
  type Gpu,
  type Machine,
  type MachineQuote,
  type ModalGpu,
  type ModalMachine,
  type Provider,
  type RunpodMachine,
} from "../../lib/runners";
import { Segmented } from "../ui/bits";
import { Callout } from "../ui/callout";
import { ErrorText, Field } from "../ui/field";

/** A quote for this machine (null: the provider's defaults). Kept on screen while the next one loads. */
export function useMachineQuote(provider: Provider, machine: Machine | null, enabled = true) {
  return useQuery({
    queryKey: ["machine-quote", provider, machine],
    queryFn: () => runners.quote(provider, machine),
    placeholderData: keepPreviousData,
    enabled,
    staleTime: 60_000,
  });
}

export function MachinePicker({
  provider,
  value,
  onChange,
  quote: given,
  idPrefix = "mp",
}: {
  provider: Provider;
  /** null: the provider's defaults from Compute */
  value: Machine | null;
  onChange: (m: Machine) => void;
  /** a quote the caller already has (the confirmation's estimate); otherwise the picker asks for one */
  quote?: MachineQuote;
  idPrefix?: string;
}) {
  const own = useMachineQuote(provider, value, !given);
  const q = given ?? own.data;
  return (
    <div className="flex flex-col gap-3 rounded-[var(--radius-control)] border border-line p-3" data-testid={`machine-${provider}`}>
      {!q && own.isPending && <p className="m-0 text-[13px] text-muted">{provider === "runpod" ? "Getting RunPod's current prices…" : "Pricing…"}</p>}
      <ErrorText error={own.error} />
      {q && (provider === "modal" ? <ModalFields q={q} m={q.machine as ModalMachine} onChange={onChange} idp={idPrefix} /> : <RunpodFields q={q} m={q.machine as RunpodMachine} onChange={onChange} idp={idPrefix} />)}
      {q?.reason && (
        <Callout tone="bad" title="Not offered right now">
          {q.reason}
        </Callout>
      )}
    </div>
  );
}

function ModalFields({ q, m, onChange, idp }: { q: MachineQuote; m: ModalMachine; onChange: (m: Machine) => void; idp: string }) {
  const gpus = q.gpus as ModalGpu[];
  const set = (patch: Partial<ModalMachine>) => onChange({ ...m, ...patch });
  const rq = q.request;
  return (
    <>
      <Field label="GPU" htmlFor={`${idp}-gpu`} hint="T4 is Modal's smallest GPU. Prices are the GPU alone.">
        <select id={`${idp}-gpu`} value={m.gpu} onChange={(e) => set({ gpu: e.target.value })} data-testid="mp-gpu">
          {gpus.map((g) => (
            <option key={g.id} value={g.id}>
              {g.name}
              {g.memory_gb ? ` · ${g.memory_gb} GB` : ""}
              {g.rate_hr ? ` · ${money(g.rate_hr)}/hr` : ""}
            </option>
          ))}
        </select>
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="CPU cores (at most)" htmlFor={`${idp}-cpu`}>
          <select id={`${idp}-cpu`} value={String(m.cpu)} onChange={(e) => set({ cpu: Number(e.target.value) })} data-testid="mp-cpu">
            {(q.cores ?? []).map((c) => (
              <option key={c} value={String(c)}>
                {c}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Memory (at most)" htmlFor={`${idp}-mem`}>
          <select id={`${idp}-mem`} value={String(m.memory_gib)} onChange={(e) => set({ memory_gib: Number(e.target.value) })} data-testid="mp-mem">
            {(q.memory ?? []).map((g) => (
              <option key={g} value={String(g)}>
                {g} GiB
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="flex flex-col gap-1 text-[13px]" aria-live="polite" data-testid="mp-split">
        <span className="tabular-nums">
          GPU <b>{money(q.gpu_hr)}/hr</b> + CPU and memory <b>up to {money(q.rest_hr)}/hr</b> = <b>up to {money(q.price_per_hr)}/hr</b>
        </span>
        {rq && (
          <span className="text-[12px] text-muted">
            You pay for what the run uses, from about {money(q.least_hr)}/hr for a light one: Modal bills the greater of a reservation ({rq.cpu === 0.125 ? "⅛" : rq.cpu} core, {rq.memory_gib} GiB
            {m.gpu ? ", so the GPU is never starved" : ""}) and actual use, never past these limits.
          </span>
        )}
      </div>
    </>
  );
}

const perGpu = (g: Gpu, cloud: string): number | null => (cloud === "SECURE" ? g.secure : g.community);

function RunpodFields({ q, m, onChange, idp }: { q: MachineQuote; m: RunpodMachine; onChange: (m: Machine) => void; idp: string }) {
  const [hideNone, setHideNone] = useState(true);
  const gpus = q.gpus as Gpu[];
  const cpus = q.cpus ?? [];
  const dflt = q.default as RunpodMachine | undefined;
  const cheapest = (cloud: string) => gpus.filter((g) => perGpu(g, cloud) != null).sort((a, b) => (perGpu(a, cloud) ?? 0) - (perGpu(b, cloud) ?? 0))[0];
  const toKind = (k: "gpu" | "cpu") => {
    if (k === m.kind) return;
    if (k === "cpu") onChange(dflt?.kind === "cpu" ? dflt : { kind: "cpu", cpu_id: cpus[0]?.id ?? "cpu3c", vcpu: 2 });
    else onChange(dflt?.kind === "gpu" ? dflt : { kind: "gpu", gpu_id: cheapest("SECURE")?.id ?? "", count: 1, cloud: "SECURE" });
  };
  return (
    <>
      <Segmented
        label="Pod type"
        value={m.kind}
        onChange={toKind}
        options={[
          { value: "gpu", label: "GPU pod" },
          { value: "cpu", label: "CPU pod" },
        ]}
      />
      {m.kind === "gpu" ? <GpuPod m={m} gpus={gpus} hideNone={hideNone} setHideNone={setHideNone} onChange={onChange} idp={idp} cheapest={cheapest} /> : <CpuPod m={m} cpus={cpus} vcpus={q.vcpus ?? []} onChange={onChange} idp={idp} />}
      <div className="flex flex-col gap-1 text-[13px]" data-testid="mp-split">
        <span className="tabular-nums">
          {m.kind === "cpu" ? "CPU pod" : "Pod"} <b>{money(q.price_per_hr)}/hr</b>
          {m.kind === "gpu" ? " (GPU, CPU and memory included)" : ""}
        </span>
        <span className="text-[12px] text-muted">Billed by the second while the pod exists; it's terminated when the run ends.</span>
      </div>
    </>
  );
}

function GpuPod({
  m,
  gpus,
  hideNone,
  setHideNone,
  onChange,
  idp,
  cheapest,
}: {
  m: Extract<RunpodMachine, { kind: "gpu" }>;
  gpus: Gpu[];
  hideNone: boolean;
  setHideNone: (v: boolean) => void;
  onChange: (m: Machine) => void;
  idp: string;
  cheapest: (cloud: string) => Gpu | undefined;
}) {
  // only GPUs this cloud offers (a price of 0 is "not offered"), and the current one even if not
  const list = gpus.filter((g) => g.id === m.gpu_id || (perGpu(g, m.cloud) != null && (!hideNone || (g.availability ?? "") !== "NONE")));
  const setCloud = (cloud: "SECURE" | "COMMUNITY") => {
    const cur = gpus.find((g) => g.id === m.gpu_id);
    onChange({ ...m, cloud, gpu_id: cur && perGpu(cur, cloud) != null ? m.gpu_id : (cheapest(cloud)?.id ?? m.gpu_id) });
  };
  return (
    <>
      <div className="flex flex-wrap items-center gap-3 text-[12.5px]">
        <Segmented
          label="Cloud"
          value={m.cloud}
          onChange={setCloud}
          options={[
            { value: "SECURE", label: "Secure" },
            { value: "COMMUNITY", label: "Community" },
          ]}
        />
        <label className="flex items-center gap-1.5 text-muted">
          <input type="checkbox" checked={hideNone} onChange={(e) => setHideNone(e.target.checked)} /> Hide GPUs with none free now
        </label>
        <label className="flex items-center gap-1.5 text-muted">
          GPUs
          <select value={String(m.count)} onChange={(e) => onChange({ ...m, count: Number(e.target.value) })} aria-label="Number of GPUs" data-testid="mp-count">
            {[1, 2, 4, 8].map((c) => (
              <option key={c} value={String(c)}>
                {c}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div role="radiogroup" aria-label="GPU" className="flex max-h-[260px] flex-col overflow-y-auto rounded-[var(--radius-control)] border border-line" data-testid="mp-gpus">
        {list.map((g) => {
          const p = perGpu(g, m.cloud);
          const on = g.id === m.gpu_id;
          const av = (g.availability ?? "").toUpperCase();
          return (
            <label key={g.id} className={`flex cursor-pointer items-center gap-2 border-b border-line px-2.5 py-1.5 text-[13px] last:border-b-0 ${on ? "bg-accent-weak" : "hover:bg-surface-2"} ${av === "NONE" ? "text-muted" : ""}`}>
              <input type="radio" name={`${idp}-gpu`} value={g.id} checked={on} onChange={() => onChange({ ...m, gpu_id: g.id })} />
              <span className="min-w-0 flex-1">
                {g.name} {g.memory ? <span className="text-muted">{g.memory} GB</span> : null}
              </span>
              {av && <span className="text-[11.5px] text-muted">{av === "NONE" ? "none free" : av.toLowerCase()}</span>}
              <span className="w-[72px] text-right tabular-nums">{p != null ? `${money(p)}/hr` : "—"}</span>
            </label>
          );
        })}
      </div>
      <span className="text-[12px] text-muted">
        Live from RunPod with your key · {list.length} of {gpus.length} shown{m.cloud === "SECURE" ? " · some cheap cards are community cloud only" : ""}. Price per GPU.
      </span>
    </>
  );
}

function CpuPod({ m, cpus, vcpus, onChange, idp }: { m: Extract<RunpodMachine, { kind: "cpu" }>; cpus: CpuType[]; vcpus: number[]; onChange: (m: Machine) => void; idp: string }) {
  const t = cpus.find((c) => c.id === m.cpu_id);
  const allowed = vcpus.filter((v) => !t || (v >= t.vcpu_min && v <= t.vcpu_max));
  return (
    <>
      <Field label="CPU type" htmlFor={`${idp}-cpu-type`}>
        <select id={`${idp}-cpu-type`} value={m.cpu_id} onChange={(e) => onChange({ ...m, cpu_id: e.target.value })} data-testid="mp-cpu-type">
          {cpus.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
              {c.ram_gb_per_vcpu ? ` · ${c.ram_gb_per_vcpu} GB per vCPU` : ""}
              {c.price_per_vcpu ? ` · $${c.price_per_vcpu}/vCPU/hr` : ""}
            </option>
          ))}
        </select>
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="vCPUs" htmlFor={`${idp}-vcpu`}>
          <select id={`${idp}-vcpu`} value={String(m.vcpu)} onChange={(e) => onChange({ ...m, vcpu: Number(e.target.value) })} data-testid="mp-vcpu">
            {allowed.map((v) => (
              <option key={v} value={String(v)}>
                {v}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Memory">
          <span className="flex h-[var(--h-control)] items-center text-[13px] text-muted">{t?.ram_gb_per_vcpu ? `${Math.round(t.ram_gb_per_vcpu * m.vcpu)} GB (follows the type)` : "follows the type"}</span>
        </Field>
      </div>
      <span className="text-[12px] text-muted">Secure cloud. No GPU: for data prep, small models, CPU-bound code.</span>
    </>
  );
}
