/** Preferences → Agents (docs/phases/M10.md §10.2): your research agents and the discussion token cap. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { AgentDot } from "../../components/discussion/Turns";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { Drawer } from "../../components/ui/drawer";
import { ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { Toolbar } from "../../components/ui/toolbar";
import { get, put, type Catalogue, type Provider } from "../../lib/api";
import { agentColor, agentsApi, fmtTokens, useMyAgents, type MyAgent, type ToolGroupId } from "../../lib/discussions";
import { TermsWarning, isSubscription } from "./terms";

const CAPS = [100_000, 300_000, 600_000, 1_000_000];

export function MyAgents() {
  const q = useMyAgents();
  const tools = useQuery({ queryKey: ["agents", "tools"], queryFn: agentsApi.tools, staleTime: 60_000 });
  const [editing, setEditing] = useState<MyAgent | "new" | null>(null);
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const remove = useMutation({ mutationFn: (id: string) => agentsApi.remove(id), onSuccess: () => (toast("Agent deleted"), void qc.invalidateQueries({ queryKey: ["agents", "mine"] })) });
  const cap = useMutation({ mutationFn: (v: number) => put("/settings", { discussion_token_cap: v }), onSuccess: () => void qc.invalidateQueries({ queryKey: ["agents", "mine"] }) });
  const groups = tools.data?.groups ?? [];
  const net = (a: MyAgent) => a.tools.some((t) => groups.find((g) => g.id === t)?.network);
  return (
    <>
      <Card className="gap-2" data-testid="my-agents">
        <CardHeader
          title={<h2>Your agents</h2>}
          actions={
            <Button size="sm" variant="primary" onClick={() => setEditing("new")} data-testid="new-agent">
              New agent
            </Button>
          }
        />
        <p className="m-0 text-[13px] text-muted">
          Agents join discussions on your experiments, questions and journal. Each has a speciality in your words, a model, and the tools it may use. No agent can change your journal, experiments, runs or questions: saving is always your button.
        </p>
        <div className="flex flex-col">
          {(q.data?.agents ?? []).map((a) => (
            <div key={a.id} className="grid grid-cols-[22px_minmax(0,1fr)_auto] items-center gap-x-2.5 gap-y-1 border-b border-line py-2.5 last:border-b-0" data-agent={a.handle}>
              <AgentDot name={a.name} color={a.color} />
              <span className="flex flex-wrap items-center gap-2">
                <b>{a.name}</b>
                <span className="text-xs text-muted">@{a.handle}</span>
                {a.builtin && <Pill>built in</Pill>}
                <Pill>{a.model.pinned ? a.model.label : "Research role"}</Pill>
                {!a.model.tools && <Pill tone="warn">no tool use</Pill>}
                {net(a) && <Pill tone="warn">uses the network</Pill>}
              </span>
              <Toolbar>
                <Button size="sm" onClick={() => setEditing(a)} data-testid={`edit-${a.handle}`}>
                  Edit
                </Button>
                {!a.builtin && (
                  <Button size="sm" variant="ghost" onClick={() => remove.mutate(a.id)}>
                    Delete
                  </Button>
                )}
              </Toolbar>
              <span className="col-start-2 col-end-4 line-clamp-2 text-[13px] text-muted">{a.speciality}</span>
            </div>
          ))}
        </div>
      </Card>
      <Card className="gap-2">
        <h2>Discussion limits</h2>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Tokens per discussion" htmlFor="ds-cap" className="w-[220px]">
            <select id="ds-cap" value={q.data?.token_cap ?? 300_000} onChange={(e) => cap.mutate(Number(e.target.value))} data-testid="token-cap">
              {[...new Set([...CAPS, q.data?.token_cap ?? 300_000])].sort((x, y) => x - y).map((x) => (
                <option key={x} value={x}>
                  {fmtTokens(x)}
                </option>
              ))}
            </select>
          </Field>
          <p className="m-0 min-w-[220px] flex-1 text-[13px] text-muted">
            Counts every token a discussion's agents use, tool calls, web searches, failed and stopped turns included. When it's reached, the agents stop and the discussion says so. A new limit applies to new discussions. One message runs at most 3 rounds and 12 agent turns.
          </p>
        </div>
        <ErrorText error={cap.error} />
      </Card>
      <Drawer open={editing !== null} onOpenChange={(v) => !v && setEditing(null)} title={editing === "new" ? "New agent" : (editing?.name ?? "")} description="A research agent for your discussions.">
        {editing !== null && <Editor key={editing === "new" ? "new" : editing.id} a={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      </Drawer>
    </>
  );
}

function Editor({ a, onClose }: { a: MyAgent | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const tools = useQuery({ queryKey: ["agents", "tools"], queryFn: agentsApi.tools, staleTime: 60_000 });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => get<Provider[]>("/providers") });
  const catalogue = useQuery({ queryKey: ["catalogue"], queryFn: () => get<Catalogue>("/providers/catalogue"), staleTime: 60_000 });
  const [name, setName] = useState(a?.name ?? "");
  const [speciality, setSpeciality] = useState(a?.speciality ?? "");
  const [provider, setProvider] = useState<string>(a?.provider_id ?? "");
  const [picked, setPicked] = useState<ToolGroupId[]>(a?.tools ?? ["journal", "papers"]);
  const [color, setColor] = useState<number | undefined>(a?.color);
  const save = useMutation({
    mutationFn: () => {
      const f = { name, speciality, provider_id: provider || null, tools: picked, ...(color ? { color } : {}) };
      return a ? agentsApi.update(a.id, f) : agentsApi.create(f);
    },
    onSuccess: (r) => {
      toast(a ? `Saved ${r.name}` : `Added ${r.name} (@${r.handle})`);
      void qc.invalidateQueries({ queryKey: ["agents", "mine"] });
      onClose();
    },
  });
  const groups = tools.data?.groups ?? [];
  const ps = providers.data ?? [];
  const chosen = ps.find((p) => p.id === provider);
  const noTools = chosen?.capabilities?.last_test?.checks?.some((c) => c.name.includes("tools") && !c.ok);
  const net = picked.filter((t) => groups.find((g) => g.id === t)?.network);
  const web = tools.data?.web_search;
  return (
    <>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Name" htmlFor="ag-name" className="min-w-[180px] flex-1" hint={name.trim() ? `Mention it as @${name.toLowerCase().replace(/[^a-z0-9]/g, "")}` : undefined}>
          <input id="ag-name" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} placeholder="e.g. Roboticist" />
        </Field>
        <div className="flex flex-col gap-1">
          <span className="text-[12.5px] font-medium">Colour</span>
          <div className="flex gap-1.5" role="group" aria-label="Colour">
            {[1, 2, 3, 4, 5, 6, 7, 8].map((c) => (
              <button key={c} type="button" aria-label={`Colour ${c}`} aria-pressed={color === c} onClick={() => setColor(c)} className="h-6 w-6 rounded-full border-2" style={{ background: agentColor(c), borderColor: color === c ? "var(--fg)" : "transparent" }} />
            ))}
          </div>
        </div>
      </div>
      <Field label="Speciality" htmlFor="ag-sp" hint={`In your words, up to 4000 characters (${speciality.length}). It's used exactly as written.`}>
        <textarea id="ag-sp" rows={5} maxLength={4000} value={speciality} onChange={(e) => setSpeciality(e.target.value)} placeholder="What this agent knows and how it should argue." />
      </Field>
      <Field label="Model" htmlFor="ag-model" hint={'"Research role" follows Preferences → Roles. A model without tool use runs this agent without tools, and its turns say so.'}>
        <select id="ag-model" value={provider} onChange={(e) => setProvider(e.target.value)}>
          <option value="">Research role</option>
          {ps.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
              {p.model ? ` · ${p.model}` : ""}
              {isSubscription(p.kind, catalogue.data) ? " (subscription)" : ""}
            </option>
          ))}
        </select>
      </Field>
      {noTools && <p className="m-0 text-[13px] text-warn">This provider's last test couldn't use tools: the agent will run without tools.</p>}
      {chosen && catalogue.data && isSubscription(chosen.kind, catalogue.data) && <TermsWarning kind={chosen.kind} catalogue={catalogue.data} />}
      <div className="flex flex-col gap-1">
        <span className="text-[12.5px] font-medium">Tools it may use</span>
        <div className="flex flex-col overflow-hidden rounded-[var(--radius-control)] border border-line" role="group" aria-label="Tools it may use">
          {groups.map((g) => (
            <label key={g.id} className="grid cursor-pointer grid-cols-[18px_minmax(0,1fr)] gap-x-2 gap-y-0.5 border-b border-line bg-surface px-3 py-2 text-[13px] last:border-b-0">
              <input type="checkbox" checked={picked.includes(g.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, g.id] : picked.filter((x) => x !== g.id))} data-tool={g.id} />
              <span>
                <b>{g.label}</b>
                {g.network && <span className="font-semibold text-warn"> · leaves this machine</span>}
              </span>
              <small className="col-start-2 text-xs text-muted">
                {g.reaches}. {g.writes || "Reads only."}
                {g.id === "web" && web && (web.available ? ` Searches with ${web.provider}.` : ` Not available now: ${web.reason}.`)}
              </small>
            </label>
          ))}
        </div>
        <span className="text-xs text-muted">{net.length ? "Every search this agent sends out is shown on its turn." : "This agent works only from what's on this machine."}</span>
      </div>
      <ErrorText error={save.error} />
      <Toolbar end>
        {a?.builtin && <span className="mr-auto text-[13px] text-muted">Built in: edit freely, can't be deleted.</span>}
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" disabled={!name.trim() || save.isPending} onClick={() => save.mutate()} data-testid="save-agent">
          Save
        </Button>
      </Toolbar>
    </>
  );
}
