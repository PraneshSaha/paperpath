/** New path → "Combine paths" (docs/phases/M8.md §8.3): two to four paths you've read, one goal. Unfinished
 * primary papers are kept (still primary); papers you've read aren't put on the new path again. The New
 * path form owns the model notice and the Build button; this hook gives it the fields and the request. */
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { onward, type CombineBody } from "../../lib/onward";
import { paths, type Depth } from "../../lib/paths";
import { cn } from "../../lib/utils";
import { ErrorText, Field } from "../ui/field";
import { QueryState } from "../ui/state";
import { DepthField, ReadChecks } from "./Onward";

const MIN = 2;
const MAX = 4;

export function useCombine(first?: string): { fields: ReactNode; ready: boolean; body: CombineBody | null } {
  const [picked, setPicked] = useState<string[]>(first ? [first] : []);
  const [goal, setGoal] = useState("");
  const [offAnchors, setOffAnchors] = useState<Set<number>>(new Set());
  const [offKnown, setOffKnown] = useState<Set<number>>(new Set());
  const [depth, setDepth] = useState<Depth>("standard");
  const list = useQuery({ queryKey: ["paths", "all"], queryFn: () => paths.list("all") });
  const ok = picked.length >= MIN && picked.length <= MAX;
  const pre = useQuery({ queryKey: ["onward", "combine", [...picked].sort()], queryFn: () => onward.combinePreview(picked), enabled: ok });
  const toggle = (id: string) => setPicked((v) => (v.includes(id) ? v.filter((x) => x !== id) : [...v, id]));
  const usable = (list.data?.items ?? []).filter((p) => p.status === "active" || p.status === "draft").sort((a, b) => Number(b.status === "active") - Number(a.status === "active"));
  const d = ok ? pre.data : undefined;
  const ready = ok && Boolean(goal.trim()) && Boolean(d);
  const body: CombineBody | null = ready
    ? {
        parent_ids: picked,
        goal: goal.trim(),
        anchor_ids: (d?.anchors ?? []).map((a) => a.paper_id).filter((a) => !offAnchors.has(a)),
        known_ids: (d?.known ?? []).map((k) => k.paper_id).filter((k) => !offKnown.has(k)),
        depth,
      }
    : null;
  const fields = (
    <div className="flex flex-col gap-4" data-testid="combine">
      <Field label={`Paths to combine (${MIN}–${MAX})`} hint={picked.length < MIN ? "Pick at least two." : picked.length > MAX ? "At most four." : "Drafts can't be combined until they're finalised."}>
        <QueryState pending={list.isPending} error={list.error}>
          <ul aria-label="Paths to combine" className="m-0 grid list-none grid-cols-1 gap-1.5 p-0 sm:grid-cols-2">
            {usable.map((p) => {
              const can = p.status === "active";
              const on = picked.includes(p.id);
              return (
                <li key={p.id}>
                  <label
                    className={cn("flex h-full items-start gap-2 rounded-[var(--radius-control)] border border-line p-2 text-[13px]", on && "border-accent bg-accent-weak", !can && "text-muted")}
                    title={can ? undefined : "Finalise this draft first"}
                  >
                    <input type="checkbox" className="mt-[3px]" checked={on} disabled={!can} onChange={() => toggle(p.id)} />
                    <span className="min-w-0">
                      <b className="block">{p.title}</b>
                      <span className="text-xs text-muted">
                        {p.archived ? "archived" : p.status} · {p.done} of {p.total} read
                      </span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        </QueryState>
      </Field>
      <Field label="The combined goal" htmlFor="combine-goal" hint="One sentence: what the new path should lead to.">
        <input id="combine-goal" value={goal} onChange={(e) => setGoal(e.target.value)} maxLength={500} placeholder="e.g. World models for robot action generation" />
      </Field>
      {ok && (
        <QueryState pending={pre.isPending} error={pre.error}>
          {d && (
            <>
              <ReadChecks
                label="Kept on the new path"
                papers={d.anchors}
                off={offAnchors}
                setOff={setOffAnchors}
                testid="combine-anchors"
                hint="Primary papers you haven't finished. They stay primary on the new path."
              />
              <ReadChecks label="Papers you've read" papers={d.known} off={offKnown} setOff={setOffKnown} testid="combine-known" hint="Not put on the new path again; it builds on them." />
            </>
          )}
        </QueryState>
      )}
      <DepthField value={depth} onChange={setDepth} />
      <ErrorText error={ok ? pre.error : null} />
    </div>
  );
  return { fields, ready, body };
}
