import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { create } from "zustand";
import { paths, type ConceptCardData, type ConceptPaper } from "../../lib/paths";
import { useSSE } from "../../lib/sse";
import { Label } from "../ui/card";
import { Drawer } from "../ui/drawer";
import { Pill } from "../ui/pill";
import { QueryState } from "../ui/state";

type Target = { id: number } | { name: string };

/** Open the concept card from anywhere (path chips, concept map, Ask answers). */
export const useConceptCard = create<{ target: Target | null; open: (t: Target) => void; close: () => void }>((set) => ({
  target: null,
  open: (target) => set({ target }),
  close: () => set({ target: null }),
}));

function Papers({ title, items }: { title: string; items: ConceptPaper[] }) {
  if (!items.length) return null;
  return (
    <div className="flex flex-col gap-1">
      <Label>{title}</Label>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {items.map((p) => (
          <li key={p.paper_id} className="text-[13px]">
            <span className="font-paper">{p.title}</span> <span className="text-muted">{p.year ?? ""}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The concept card: name, description, papers that introduce / use it, prerequisites. Mounted once in the shell. */
function Mastery({ m }: { m: ConceptCardData["mastery"] }) {
  if (!m)
    return (
      <div className="flex flex-wrap items-center gap-2" data-testid="mastery">
        <Pill>not yet seen</Pill>
        <span className="text-xs text-muted">Mastery starts with the first quiz question or review card on it.</span>
      </div>
    );
  const pct = Math.round(m.value * 100);
  const tone = m.level === "mastered" ? "good" : m.level === "learning" ? "warn" : "bad";
  return (
    <div className="flex flex-col gap-1.5" data-testid="mastery">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={tone}>{m.level}</Pill>
        <span className="text-[13px] tabular-nums">mastery {pct}%</span>
        <span className="text-xs text-muted">
          from {m.n_obs} {m.n_obs === 1 ? "answer" : "answers"} (quizzes and reviews)
        </span>
      </div>
      <div className="score-bar" aria-hidden>
        <i style={{ width: `${pct}%`, background: `var(--${tone})` }} />
      </div>
    </div>
  );
}

export function ConceptDrawer() {
  const { target, open, close } = useConceptCard();
  const key = target ? ("id" in target ? `id:${target.id}` : `name:${target.name.toLowerCase()}`) : "";
  const qc = useQueryClient();
  // mastery moves with every quiz and review
  useSSE(() => void qc.invalidateQueries({ queryKey: ["concept"] }), ["review.changed", "quiz.changed", "habit.changed"]);
  const q = useQuery({
    queryKey: ["concept", key],
    queryFn: () => (target && "id" in target ? paths.concept(target.id) : paths.conceptByName((target as { name: string }).name)),
    enabled: Boolean(target),
    retry: false,
  });
  const c = q.data;
  return (
    <Drawer
      open={Boolean(target)}
      onOpenChange={(v) => !v && close()}
      title={c?.name ?? (target && "name" in target ? target.name : "Concept")}
      description={c?.aliases.length ? `Also called ${c.aliases.join(", ")}` : undefined}
    >
      <QueryState pending={q.isPending} error={q.error}>
        {c && (
          <div className="flex flex-col gap-4">
            <p>{c.description || "No description yet."}</p>
            <Mastery m={c.mastery} />
            <Papers title="Introduced by" items={c.papers.introduces} />
            <Papers title="Used by" items={[...c.papers.uses, ...c.papers.improves]} />
            {c.prerequisites.length > 0 && (
              <div className="flex flex-col gap-1">
                <Label>Builds on</Label>
                <div className="flex flex-wrap gap-1.5">
                  {c.prerequisites.map((p) => (
                    <button key={p.id} type="button" className="chip" onClick={() => open({ id: p.id })}>
                      {p.name}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {c.leads_to.length > 0 && (
              <div className="flex flex-col gap-1">
                <Label>Leads to</Label>
                <div className="flex flex-wrap gap-1.5">
                  {c.leads_to.map((p) => (
                    <button key={p.id} type="button" className="chip" onClick={() => open({ id: p.id })}>
                      {p.name}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {c.paths.length > 0 && (
              <div className="flex flex-col gap-1">
                <Label>On your paths</Label>
                {c.paths.map((p) => (
                  <Link key={p.id} to="/paths/$pathId" params={{ pathId: p.id }} onClick={close} className="text-[13px] text-accent hover:underline">
                    {p.title}
                  </Link>
                ))}
              </div>
            )}
          </div>
        )}
      </QueryState>
    </Drawer>
  );
}
