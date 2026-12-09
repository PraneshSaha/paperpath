import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { BusyPill, Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { del, get, patch, post, type Catalogue, type Provider, type TestResult } from "../../lib/api";
import { ProviderForm, type ProviderDraft } from "./ProviderForm";
import { isSubscription, SubscriptionPill } from "./terms";

function describe(p: Provider): string {
  switch (p.kind) {
    case "claude_code":
      return `Claude Code CLI · ${p.model ?? "CLI default model"} · built-in tools disabled`;
    case "codex":
      return `Codex · ${p.model ?? "model from ~/.codex/config.toml"}`;
    case "api":
      return `${p.provider} API · ${p.model} · ${p.has_key ? "key in OS keychain" : "no key stored"}`;
    case "ollama":
      return `Ollama · ${p.model} · ${p.base_url ?? "http://localhost:11434"}`;
  }
}

export function TestBadge({ r }: { r: TestResult }) {
  if (!r.ok) {
    const err = r.error ?? r.checks?.find((c) => !c.ok)?.error ?? "no correct reply";
    return (
      <Pill tone="bad" wrap>
        ✗ {err}
      </Pill>
    );
  }
  const ms = r.checks?.[0]?.ms;
  const secs = ms !== undefined ? ` in ${(ms / 1000).toFixed(1)} s` : "";
  return r.full_capability ? (
    <Pill tone="good" wrap>
      ✓ connected{secs} · tools + structured output OK
    </Pill>
  ) : (
    <Pill tone="warn" wrap>
      ✓ connected{secs} · limited: failed tools + structured output
    </Pill>
  );
}

function ProviderCard({
  p,
  catalogue,
  test,
  onTest,
  onDefault,
  onEdit,
  onRemove,
}: {
  p: Provider;
  catalogue: Catalogue;
  test: TestResult | "running" | undefined;
  onTest: () => void;
  onDefault: () => void;
  onEdit: () => void;
  onRemove: () => void;
}) {
  const result = test === "running" ? undefined : (test ?? p.capabilities?.last_test);
  const sub = isSubscription(p.kind, catalogue);
  return (
    <Card data-testid={`provider-${p.name}`} className="gap-1.5">
      <CardHeader
        title={<b>{p.name}</b>}
        badges={
          <>
            {p.is_default && <Pill tone="acc">default</Pill>}
            {sub && <SubscriptionPill />}
          </>
        }
        actions={
          <>
            <Button size="sm" onClick={onTest} disabled={test === "running"}>
              Test
            </Button>
            {!p.is_default && !sub && (
              <Button size="sm" variant="ghost" onClick={onDefault}>
                Make default
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={onEdit}>
              Edit
            </Button>
            <Button size="sm" variant="danger" aria-label={`Remove ${p.name}`} onClick={onRemove}>
              Remove
            </Button>
          </>
        }
      />
      <span className="text-xs text-muted">{describe(p)}</span>
      {test === "running" ? (
        <div>
          <BusyPill>testing…</BusyPill>
        </div>
      ) : (
        result && (
          <div>
            <TestBadge r={result} />
          </div>
        )
      )}
    </Card>
  );
}

export function Providers() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => get<Provider[]>("/providers") });
  const catalogue = useQuery({ queryKey: ["catalogue"], queryFn: () => get<Catalogue>("/providers/catalogue"), staleTime: 60_000 });
  const [mode, setMode] = useState<{ edit?: Provider; add?: boolean }>({});
  const [tests, setTests] = useState<Record<string, TestResult | "running">>({});
  const refresh = () => qc.invalidateQueries({ queryKey: ["providers"] });

  const remove = useMutation({
    mutationFn: (id: string) => del(`/providers/${id}`),
    onSuccess: () => {
      refresh();
      qc.invalidateQueries({ queryKey: ["routing"] });
      toast("Provider removed");
    },
  });
  const makeDefault = useMutation({
    mutationFn: (id: string) => patch(`/providers/${id}`, { is_default: true }),
    onSuccess: refresh,
  });

  async function runTest(id: string) {
    setTests((t) => ({ ...t, [id]: "running" }));
    try {
      const r = await post<TestResult>(`/providers/${id}/test`);
      setTests((t) => ({ ...t, [id]: r }));
      refresh(); // the result is saved server-side; Roles reads it from there
    } catch (e) {
      setTests((t) => ({ ...t, [id]: { ok: false, error: e instanceof Error ? e.message : String(e) } }));
    }
  }

  async function save(d: ProviderDraft) {
    if (mode.edit) {
      const { name, model, base_url, api_key } = d;
      await patch(`/providers/${mode.edit.id}`, { name, model, base_url, ...(api_key ? { api_key } : {}) });
      toast("Provider saved");
    } else {
      const p = await post<Provider>("/providers", d);
      toast(`${p.name} added`);
    }
    setMode({});
    refresh();
  }

  return (
    <QueryState pending={providers.isPending || catalogue.isPending} error={providers.error ?? catalogue.error}>
      {providers.data && catalogue.data && (
        <div className="flex flex-col gap-3">
          {providers.data.length === 0 && !mode.add && (
            <Callout title="No AI provider yet">
              Add one to build paths, ask about passages and get quizzes. An <b>Anthropic API key</b> is the recommended choice; any
              provider pydantic-ai supports works too, and Ollama runs models locally.
            </Callout>
          )}
          {providers.data.length > 0 && !providers.data.some((p) => p.is_default) && (
            <Callout tone="warn" title="No default provider">
              Subscription-login providers can't be the default. Add an API-key or Ollama provider, or route each role in Agent roles.
            </Callout>
          )}
          {providers.data.map((p) =>
            mode.edit?.id === p.id ? (
              <ProviderForm key={p.id} catalogue={catalogue.data} initial={p} onSubmit={save} onCancel={() => setMode({})} />
            ) : (
              <ProviderCard
                key={p.id}
                p={p}
                catalogue={catalogue.data}
                test={tests[p.id]}
                onTest={() => runTest(p.id)}
                onDefault={() => makeDefault.mutate(p.id)}
                onEdit={() => setMode({ edit: p })}
                onRemove={() => remove.mutate(p.id)}
              />
            ),
          )}
          {mode.add ? (
            <ProviderForm catalogue={catalogue.data} onSubmit={save} onCancel={() => setMode({})} />
          ) : (
            <Button className="self-start" onClick={() => setMode({ add: true })}>
              + Add provider
            </Button>
          )}
        </div>
      )}
    </QueryState>
  );
}
