/** The package list for an exercise env, and Install as the explicit confirmation (docs/phases/M5.md §1.4). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { bytes, impl, useLiveLog, type EnvState } from "../../lib/impl";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Card, Label } from "../ui/card";
import { ErrorText } from "../ui/field";
import { BusyPill, Pill } from "../ui/pill";

/** `noun` is what needs it: an exercise level, or (M9a) an experiment, whose packages you wrote yourself. */
export function EnvConfirm({ env, levelTitle, noun = "level" }: { env: EnvState; levelTitle: string | null; noun?: "level" | "experiment" | "notebook" }) {
  const qc = useQueryClient();
  const est = useQuery({ queryKey: ["impl", "env-estimate", env.hash], queryFn: () => impl.env(env.hash, true), staleTime: Infinity });
  const [log, setLog] = useLiveLog({ env: env.hash });
  const install = useMutation({
    mutationFn: () => impl.install(env.hash),
    onSuccess: () => {
      setLog([]);
      void qc.invalidateQueries({ queryKey: ["impl"] });
    },
  });
  const stop = useMutation({ mutationFn: () => impl.stopInstall(env.hash) });
  const installing = env.status === "installing" || install.isPending;
  useEffect(() => {
    if (env.status === "ready") void qc.invalidateQueries({ queryKey: ["impl"] });
  }, [env.status, qc]);
  const unknown = env.packages.filter((p) => !p.allowlisted);
  const unpinned = env.packages.filter((p) => !p.pinned);
  const dl = est.data?.download_bytes;

  return (
    <Card className="gap-3" data-testid="env-confirm" data-env-status={env.status}>
      <Label>Python environment for this {noun}</Label>
      <p className="text-[13.5px]">
        {levelTitle ? <b>{levelTitle}</b> : `This ${noun}`} needs these packages, installed once into their own environment on your machine with uv.
        {noun === "level"
          ? " Levels and exercises with the same list share it."
          : noun === "notebook"
            ? " It's the experiment's requirements.txt plus the kernel's own ipykernel and jupyter_client."
            : " Experiments and exercises with the same list share it."}
      </p>
      <ul className="pkgs" aria-label="Packages">
        {env.packages.map((p) => (
          <li key={p.req} className={p.allowlisted ? "" : "flag"} data-testid="pkg" data-allowlisted={p.allowlisted}>
            <code>{p.req}</code>
            {!p.allowlisted && <Pill tone="warn">not on the usual list</Pill>}
            {!p.pinned && <Pill tone="warn">no exact version</Pill>}
          </li>
        ))}
      </ul>
      {unknown.length > 0 && (
        <Callout tone="warn" title="Check these before installing">
          {unknown.map((p) => p.name).join(", ")} {unknown.length === 1 ? "isn't" : "aren't"} among the packages exercises normally use (torch, numpy,
          scipy, pytest, tensorboard, datasets…).{" "}
          {noun === "level" ? <>The exercise was written by a model: make sure you recognise {unknown.length === 1 ? "it" : "them"}.</> : <>Check the spelling: a misspelt name can install someone else's package.</>}
        </Callout>
      )}
      {unpinned.length > 0 && unknown.length === 0 && <p className="text-[12.5px] text-warn">Some versions aren't pinned, so uv picks the newest.</p>}
      <p className="text-[12.5px] text-muted" data-testid="env-size">
        Download: {est.isPending ? "estimating…" : dl == null ? "size unknown (estimated from PyPI when online)" : `about ${bytes(dl)} (the packages listed; their own dependencies add more)`}
        {" · "}folder <code>envs/{env.hash.slice(0, 8)}…</code>
      </p>
      <p className="text-[12.5px] text-muted">
        {noun === "level" ? "Exercise" : noun === "notebook" ? "Notebook" : "Experiment"} code runs on your machine in its own folder, with a clean environment (no API keys) and a time limit. It isn't a security sandbox.
      </p>
      {env.status === "failed" && <Callout tone="bad" title="The install failed">{env.error}</Callout>}
      {env.uv === false && <Callout tone="bad">uv isn't installed or on PATH, so environments can't be created.</Callout>}
      <div className="flex flex-wrap items-center gap-2">
        {installing ? (
          <>
            <BusyPill>Installing…</BusyPill>
            <Button size="sm" variant="danger" onClick={() => stop.mutate()} disabled={stop.isPending} data-testid="env-stop">
              Stop
            </Button>
          </>
        ) : (
          <Button variant="primary" onClick={() => install.mutate()} data-testid="env-install">
            {env.status === "failed" ? "Try again" : "Install"}
          </Button>
        )}
      </div>
      <ErrorText error={install.error} />
      {(installing || log.length > 0) && (
        <pre className="console max-h-[220px] overflow-auto" data-testid="env-log">
          {log.length ? log.slice(-200).join("\n") : "Starting uv…"}
        </pre>
      )}
    </Card>
  );
}
