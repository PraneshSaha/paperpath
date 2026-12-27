/** The optional Reproduce goal (docs/phases/M16.md §16.1.6): a chip beside the step bar (never one of the
 * steps) and a card with the goal's experiments, guided reproduction (M5's levels, at /reproduce) and the
 * learner's own "Mark reproduced" with a note. It never gates finishing. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { reproduce, useReproduce, type ReproduceStatus } from "../../lib/steps";
import { shortTitle } from "../../lib/onward";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Card, CardHeader } from "../ui/card";
import { Callout } from "../ui/callout";
import { ErrorText } from "../ui/field";
import { Pill } from "../ui/pill";
import { CodePill } from "./Pass4";

const CHIP: Record<ReproduceStatus, string> = { none: "Reproduce · optional", active: "Reproduce · active", done: "✓ Reproduced" };

/** After the step bar, outside its › sequence. `onClick`: where the card is on this page; otherwise a link to the
 * wide passes page, where the card is. */
export function ReproduceChip({ status, paperId, pathId, onClick }: { status: ReproduceStatus; paperId: number; pathId?: string | null; onClick?: () => void }) {
  const props = { className: "repchip", "data-s": status, title: "A separate, optional goal: it never gates finishing", "data-testid": "reproduce-chip" };
  if (onClick)
    return (
      <button type="button" {...props} onClick={onClick}>
        {CHIP[status]}
      </button>
    );
  return (
    <Link to="/read/$paperId/passes" params={{ paperId: String(paperId) }} search={pathId ? { path: pathId } : {}} hash="reproduce" {...props}>
      {CHIP[status]}
    </Link>
  );
}

/** Bring the Reproduce card into view and flash it (the chip's click where the card is on the page). */
export function showReproduceCard() {
  const el = document.querySelector<HTMLElement>('[data-card="reproduce"]');
  if (!el) return;
  el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  el.classList.remove("answer-flash");
  void el.offsetWidth;
  el.classList.add("answer-flash");
  setTimeout(() => el.classList.remove("answer-flash"), 1600);
}

const STATUS_TONE = { done: "good", running: "acc", planned: "neutral", dropped: "neutral" } as const;

export function ReproduceCard({ paperId, title, pathId, heading = "Going further: Reproduce" }: { paperId: number; title: string; pathId?: string | null; heading?: string }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useReproduce(paperId, pathId);
  const [noting, setNoting] = useState(false);
  const [note, setNote] = useState("");
  const [drawer, setDrawer] = useState(false);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["reproduce", paperId] });
    void qc.invalidateQueries({ queryKey: ["steps", paperId] });
  };
  const set = useMutation({ mutationFn: (v: { status: "active" | "done"; note?: string }) => reproduce.set(paperId, v.status, v.note), onSuccess: refresh });
  const remove = useMutation({ mutationFn: () => reproduce.remove(paperId), onSuccess: () => (refresh(), toast("Reproduce goal removed")) });
  const r = q.data;
  const st = r?.status ?? "none";
  const g = r?.current;
  return (
    <Card tight data-card="reproduce" id="reproduce" data-testid="reproduce-card">
      <CardHeader title={<h3 className="text-[14px]">{heading}</h3>} badges={<Pill tone={st === "done" ? "good" : st === "active" ? "acc" : "neutral"}>{st === "done" ? "reproduced" : st === "active" ? "active" : "optional"}</Pill>} />
      {st === "none" ? (
        <>
          <span className="text-xs text-muted">Reproducing the paper's results is a separate goal. It never gates the passes, the quiz or Finish, and it's counted on its own.</span>
          <Button size="sm" className="self-start" onClick={() => set.mutate({ status: "active" })} disabled={set.isPending || !r} data-testid="reproduce-set">
            Set a Reproduce goal
          </Button>
        </>
      ) : (
        <>
          <div className="flex flex-col gap-1.5">
            {r?.experiments.length ? (
              r.experiments.map((e) => (
                <div key={e.id} className="exp-row" data-testid="reproduce-exp">
                  <span className="min-w-0 flex-1 truncate" title={e.title}>
                    {e.title}
                  </span>
                  <Pill tone={STATUS_TONE[e.status]}>{e.status}</Pill>
                  <CodePill code={e.code} />
                  <Button size="sm" asChild>
                    <Link to="/journal/$expId" params={{ expId: e.id }}>
                      Open
                    </Link>
                  </Button>
                </div>
              ))
            ) : (
              <span className="text-xs text-muted">No reproduction experiments yet.</span>
            )}
          </div>
          {g && (
            <div className="exp-row" data-testid="guided">
              <span className="min-w-0 flex-1">
                <b className="font-semibold">Guided reproduction</b>
                <br />
                <span className="text-xs text-muted">Levels written and tested for you: components, assemble, train on a subset</span>
              </span>
              <Pill>
                {g.levels_passed}/{g.levels}
              </Pill>
              <Button size="sm" asChild>
                <Link to="/paths/$pathId/papers/$nodeId/reproduce" params={{ pathId: g.path_id, nodeId: g.node_id }} search={{}} data-testid="guided-open">
                  Open
                </Link>
              </Button>
            </div>
          )}
          <Button size="sm" className="self-start" onClick={() => setDrawer(true)} data-testid="reproduce-experiment">
            Start a reproduction experiment
          </Button>
          {st === "active" &&
            (noting ? (
              <form
                className="flex flex-col gap-1.5"
                onSubmit={(e) => {
                  e.preventDefault();
                  set.mutate({ status: "done", note: note.trim() }, { onSuccess: () => (setNoting(false), toast("Marked reproduced")) });
                }}
              >
                <label className="flex flex-col gap-1 text-[13px] font-medium">
                  What did you reproduce?
                  <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} placeholder="e.g. the phone probe within 3 points of Table 1" autoFocus data-testid="reproduce-note" />
                </label>
                <div className="flex flex-wrap gap-1.5">
                  <Button size="sm" variant="primary" type="submit" disabled={set.isPending} data-testid="reproduce-done">
                    Mark reproduced
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setNoting(false)}>
                    Cancel
                  </Button>
                </div>
              </form>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                <Button size="sm" onClick={() => setNoting(true)} data-testid="reproduce-mark">
                  Mark reproduced…
                </Button>
                <Button size="sm" variant="ghost" onClick={() => remove.mutate()} disabled={remove.isPending} data-testid="reproduce-remove">
                  Remove goal
                </Button>
              </div>
            ))}
          {st === "done" && (
            <Callout tone="good">
              <span className="flex flex-wrap items-center justify-between gap-2">
                <span data-testid="reproduce-note-shown">✓ {r?.note || "Reproduced"}</span>
                <Button size="sm" variant="ghost" onClick={() => set.mutate({ status: "active" })} disabled={set.isPending} data-testid="reproduce-reopen">
                  Reopen
                </Button>
              </span>
            </Callout>
          )}
        </>
      )}
      <ErrorText error={q.error ?? set.error ?? remove.error} />
      <StartExperimentDrawer
        open={drawer}
        onClose={() => setDrawer(false)}
        prefill={{
          title: `Reproduce: ${shortTitle(title)}`.slice(0, 200),
          hypothesis: "",
          papers: [{ id: paperId, title, year: null }],
          from: "the Reproduce goal",
          purpose: { kind: "reproduce", paperId },
        }}
      />
    </Card>
  );
}
