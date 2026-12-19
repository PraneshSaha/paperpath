import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useToast } from "../../components/toast";
import { Callout } from "../../components/ui/callout";
import { Card } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { get, put, type Provider, type Routing } from "../../lib/api";
import { isSubscription, SubscriptionPill } from "./terms";

const ROLE_LABEL: Record<string, [string, string]> = {
  default: ["Default", "Used by any role you don't set below"],
  path_builder: ["Path builder", "Every model step of a path build, unless set below; also open problems"],
  path_topic: ["Path · topic & checks", "Topic analysis with database searches, and the survey check"],
  path_concepts: ["Path · concepts", "Tags each paper's concepts: the slowest step, a faster model helps"],
  path_pedagogy: ["Path · stage notes", "Stage names, reading notes and bridges"],
  reader_qa: ["Reader Q&A", "Popover answers and threads, streamed"],
  quiz: ["Quiz generation", "End-of-paper quizzes"],
  grader: ["Quiz & review grading", "Runs often: a cheaper model is fine if it passes Test"],
  impl: ["Implementation exercises", "Code-heavy"],
  socratic: ["Socratic opponent", "Open-problems debate: hardest reasoning"],
  research: ["Research agents", "Your agents in discussions, unless an agent has its own model; and discussion summaries"],
};

/** What a role should warn about: the routed provider's last Test result, and subscription logins. */
function RoleStatus({ p }: { p: Provider | undefined }) {
  if (!p) return <Pill tone="bad">no provider: set a default</Pill>;
  const t = p.capabilities?.last_test;
  return (
    <>
      {isSubscription(p.kind) && <SubscriptionPill />}
      {!t && <Pill>not tested</Pill>}
      {t && !t.ok && <Pill tone="bad">last test failed</Pill>}
      {t?.ok && !t.full_capability && (
        <Pill tone="warn" wrap>
          limited: failed tools + structured output
        </Pill>
      )}
    </>
  );
}

export function Roles() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const routing = useQuery({ queryKey: ["routing"], queryFn: () => get<Routing>("/routing") });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => get<Provider[]>("/providers") });
  const save = useMutation({
    mutationFn: (body: Record<string, string | null>) => put<Routing>("/routing", body),
    onSuccess: (data) => {
      qc.setQueryData(["routing"], data);
      toast("Routing saved");
    },
  });
  return (
    <QueryState pending={routing.isPending || providers.isPending} error={routing.error ?? providers.error}>
      {routing.data && providers.data && providers.data.length === 0 && <Callout>Add a provider first (AI providers tab).</Callout>}
      {routing.data && providers.data && providers.data.length > 0 && (
        <Card className="overflow-x-auto">
          <table>
            <thead>
              <tr>
                <th>Agent role</th>
                <th>Provider</th>
                <th className="hidden sm:table-cell">Notes</th>
              </tr>
            </thead>
            <tbody>
              {routing.data.roles
                .filter((r) => r !== "default")
                .map((role) => {
                  const [label, note] = ROLE_LABEL[role] ?? [role, ""];
                  const def = providers.data.find((p) => p.is_default);
                  const parent = routing.data.parents?.[role];
                  const parentP = parent ? providers.data.find((p) => p.id === routing.data.routing[parent]) : undefined;
                  const fallback = parentP ?? def; // an unset sub-role uses its parent's provider, then the default
                  const routed = providers.data.find((p) => p.id === routing.data.routing[role]) ?? fallback;
                  const unsetLabel = parent
                    ? `Same as ${ROLE_LABEL[parent]?.[0] ?? parent}${fallback ? ` (${fallback.name})` : ""}`
                    : `Default${def ? ` (${def.name})` : " (none set)"}`;
                  return (
                    <tr key={role} data-role={role} data-parent={parent ?? undefined}>
                      <td className={parent ? "pl-6" : undefined}>
                        <label htmlFor={`role-${role}`} className="cell-line">
                          {label}
                        </label>
                      </td>
                      <td>
                        <div className="flex flex-col items-start gap-1">
                          <select id={`role-${role}`} value={routing.data.routing[role] ?? ""} onChange={(e) => save.mutate({ [role]: e.target.value || null })}>
                            <option value="">{unsetLabel}</option>
                            {providers.data.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.name}
                                {p.model ? ` · ${p.model}` : ""}
                              </option>
                            ))}
                          </select>
                          <div className="flex flex-wrap gap-1 empty:hidden">
                            <RoleStatus p={routed} />
                          </div>
                        </div>
                      </td>
                      <td className="hidden text-[13px] text-muted sm:table-cell">
                        <span className="cell-line">{note}</span>
                      </td>
                    </tr>
                  );
                })}
            </tbody>
          </table>
          <ErrorText error={save.error} />
        </Card>
      )}
    </QueryState>
  );
}
