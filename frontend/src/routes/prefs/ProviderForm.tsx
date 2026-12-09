import { useState, type FormEvent } from "react";
import { Button } from "../../components/ui/button";
import { Card } from "../../components/ui/card";
import { CheckboxField, ErrorText, Field } from "../../components/ui/field";
import { Toolbar } from "../../components/ui/toolbar";
import { isSubscription, TermsWarning } from "./terms";
import type { Catalogue, Provider, ProviderKind } from "../../lib/api";

export interface ProviderDraft {
  kind: ProviderKind;
  name: string;
  provider: string | null;
  model: string | null;
  base_url: string | null;
  api_key?: string;
  is_default?: boolean;
}

/** Order = recommendation: API key first; subscription logins last and marked. */
const KIND_LABEL: Record<ProviderKind, string> = {
  api: "API key (recommended: Anthropic, OpenAI, any pydantic-ai provider)",
  ollama: "Ollama (local)",
  claude_code: "Claude Code subscription (not recommended)",
  codex: "Codex / ChatGPT subscription (not recommended)",
};

const DEFAULT_NAME: Record<ProviderKind, string> = { claude_code: "Claude Code", codex: "Codex", api: "", ollama: "Ollama" };

/** Validation the backend also enforces; checked here so the user sees it before submitting. */
export function validate(d: ProviderDraft, editing: boolean): string | null {
  if (!d.name.trim()) return "Give the provider a name.";
  if (d.kind === "api") {
    if (!d.provider) return "Pick a pydantic-ai provider.";
    if (!d.model?.trim()) return "Enter a model name.";
    if (!editing && !d.api_key?.trim() && d.provider !== "test") return "An API key is required."; // `test`: dev-only fake
  }
  if (d.kind === "ollama" && !d.model?.trim()) return "Pick or type an Ollama model.";
  return null;
}

export function ProviderForm({
  catalogue,
  initial,
  onSubmit,
  onCancel,
}: {
  catalogue: Catalogue;
  initial?: Provider;
  onSubmit: (d: ProviderDraft) => Promise<unknown>;
  onCancel: () => void;
}) {
  const editing = Boolean(initial);
  const [d, setD] = useState<ProviderDraft>(
    initial
      ? { kind: initial.kind, name: initial.name, provider: initial.provider, model: initial.model, base_url: initial.base_url }
      : { kind: "api", name: "", provider: null, model: null, base_url: null },
  );
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<ProviderDraft>) => setD((x) => ({ ...x, ...p }));

  const pickKind = (kind: ProviderKind) =>
    set({ kind, name: DEFAULT_NAME[kind], provider: null, model: kind === "codex" ? catalogue.codex.default_model : null, base_url: null, api_key: "", is_default: false });

  async function submit(e: FormEvent) {
    e.preventDefault();
    const msg = validate(d, editing);
    if (msg) return setError(msg);
    setBusy(true);
    setError(null);
    try {
      const body = { ...d };
      if (!body.api_key) delete body.api_key; // blank on edit = keep the stored key
      await onSubmit(body);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label={editing ? "Edit provider" : "Add provider"}>
      <Card>
      <h2>{editing ? `Edit ${initial?.name}` : "Add an AI provider"}</h2>
      {!editing && (
        <Field label="Kind" htmlFor="pv-kind">
          <select id="pv-kind" value={d.kind} onChange={(e) => pickKind(e.target.value as ProviderKind)}>
            {(Object.keys(KIND_LABEL) as ProviderKind[]).map((k) => (
              <option key={k} value={k}>
                {KIND_LABEL[k]}
              </option>
            ))}
          </select>
        </Field>
      )}
      <KindHint kind={d.kind} catalogue={catalogue} />
      <TermsWarning kind={d.kind} catalogue={catalogue} />
      {d.kind === "api" && !editing && (
        <Field label="Provider" htmlFor="pv-provider" hint="Generated from the installed pydantic-ai, so any provider it supports works.">
          <select id="pv-provider" value={d.provider ?? ""} onChange={(e) => set({ provider: e.target.value || null, name: d.name || e.target.value })}>
            <option value="">Choose…</option>
            {catalogue.api.map((p) => (
              <option key={p.id} value={p.id} disabled={!p.installed}>
                {p.id}
                {p.installed ? "" : ` (needs ${p.install_hint})`}
              </option>
            ))}
          </select>
        </Field>
      )}
      <Field label="Name" htmlFor="pv-name">
        <input id="pv-name" value={d.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      {d.kind === "ollama" ? (
        <Field label="Model" htmlFor="pv-model" hint={catalogue.ollama.reachable ? undefined : "Ollama isn't reachable; type a model name."}>
          <input id="pv-model" list="ollama-models" value={d.model ?? ""} onChange={(e) => set({ model: e.target.value })} placeholder="qwen3:1.7b" />
          <datalist id="ollama-models">
            {catalogue.ollama.models.map((m) => (
              <option key={m.name} value={m.name}>{`${m.size_gb} GB`}</option>
            ))}
          </datalist>
        </Field>
      ) : (
        <Field
          label={d.kind === "api" ? "Model" : "Model (optional)"}
          htmlFor="pv-model"
          hint={d.kind === "claude_code" ? "Blank uses the CLI's default model." : undefined}
        >
          <input id="pv-model" value={d.model ?? ""} onChange={(e) => set({ model: e.target.value || null })} />
        </Field>
      )}
      {d.kind === "api" && (
        <Field label={editing ? "API key (blank keeps the stored key)" : "API key"} htmlFor="pv-key" hint="Stored in your OS keychain, never in the database.">
          <input id="pv-key" type="password" autoComplete="off" value={d.api_key ?? ""} onChange={(e) => set({ api_key: e.target.value })} />
        </Field>
      )}
      {(d.kind === "api" || d.kind === "ollama") && (
        <Field label="Base URL (optional)" htmlFor="pv-url">
          <input id="pv-url" value={d.base_url ?? ""} onChange={(e) => set({ base_url: e.target.value || null })} placeholder={d.kind === "ollama" ? "http://localhost:11434" : ""} />
        </Field>
      )}
      {!editing && !isSubscription(d.kind, catalogue) && (
        <CheckboxField label="Make this the default provider" checked={Boolean(d.is_default)} onChange={(v) => set({ is_default: v })} />
      )}
      <ErrorText error={error} />
      <Toolbar end>
        <Button onClick={onCancel}>Cancel</Button>
        <Button variant="primary" type="submit" disabled={busy}>
          {busy ? "Saving…" : editing ? "Save" : "Add provider"}
        </Button>
      </Toolbar>
      </Card>
    </form>
  );
}

function KindHint({ kind, catalogue }: { kind: ProviderKind; catalogue: Catalogue }) {
  let text: string | null = null;
  let tone = "text-muted";
  if (kind === "claude_code") {
    text = catalogue.claude_code.cli
      ? "Uses your Claude Code login through the local `claude` CLI. Its built-in tools are disabled; it can only call PaperPath's tools."
      : "`claude` isn't on your PATH. Install Claude Code and log in first.";
    if (!catalogue.claude_code.cli) tone = "text-warn";
  } else if (kind === "codex") {
    text = catalogue.codex.usable ? "Uses your Codex CLI's ChatGPT login (~/.codex/auth.json, read-only)." : catalogue.codex.hint ?? "Run `codex login` first.";
    if (!catalogue.codex.usable) tone = "text-warn";
  } else if (kind === "ollama") {
    text = catalogue.ollama.reachable
      ? `${catalogue.ollama.models.length} local models found. Small models (<7B) are usually too weak for quizzes and grading.`
      : "Ollama isn't reachable. Start it with `ollama serve`.";
    if (!catalogue.ollama.reachable) tone = "text-warn";
  }
  return text ? <p className={`text-[13px] ${tone}`}>{text}</p> : null;
}
