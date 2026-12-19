/** A primary paper's steps in the reader (docs/phases/M10a.md): the cards under the passes (quiz,
 * implementation, finish), the "reopened" notice and "Before you finish". The rule is the server's. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Flag, Lock } from "lucide-react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { Pill } from "../../components/ui/pill";
import { Popover, type Anchor } from "../../components/ui/popover";
import { reader } from "../../lib/library";
import { steps, type Steps, type StepsPath } from "../../lib/steps";

const pct = (x: number | null) => (x == null ? "" : `${Math.round(x * 100)}%`);
const LOCK = <Lock size={10} strokeWidth={2.2} className="inline" />;

/** Finished before primary papers needed every step: reopened, said once. */
export function ReopenedNotice({ s }: { s: Steps }) {
  const qc = useQueryClient();
  const seen = useMutation({ mutationFn: () => steps.seen(s.paper_id), onSuccess: () => void qc.invalidateQueries({ queryKey: ["steps", s.paper_id] }) });
  if (!s.reopened) return null;
  return (
    <div data-testid="steps-reopened">
      <Callout tone="warn">
        <span>
          You marked this paper finished before primary papers needed every step, so it's open again. Still to do: {s.missing.join(", ")}. Your answers, quiz and code are kept.
        </span>
        <Button size="sm" variant="ghost" className="self-start" onClick={() => seen.mutate()}>
          OK
        </Button>
      </Callout>
    </div>
  );
}

function QuizCard({ s, p }: { s: Steps; p: StepsPath }) {
  const q = p.quiz;
  const pill =
    q.status === "passed" ? <Pill tone="good">Passed{q.best != null ? ` · ${pct(q.best)}` : ""}</Pill>
    : q.status === "below" ? <Pill tone="warn">{pct(q.score)} · below 70%: retake</Pill>
    : q.status === "locked" ? <Pill>{LOCK} After the five passes</Pill>
    : q.status === "waiting" ? <Pill>{LOCK} After earlier papers on the path</Pill>
    : q.status === "generating" ? <Pill tone="acc">Being written</Pill>
    : <Pill tone="acc">Ready</Pill>; // prettier-ignore
  const open = q.status === "ready" || q.status === "below" || q.status === "generating";
  return (
    <Card tight data-card="quiz" className={q.status === "locked" || q.status === "waiting" ? "opacity-60" : undefined}>
      <CardHeader title="Quiz" badges={pill} />
      <span className="text-xs text-muted">Pass with 70% or more. Missed questions become review cards either way.</span>
      {open && (
        <Button size="sm" variant="primary" className="self-start" asChild>
          <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId: p.path_id, nodeId: p.node_id }}>
            {q.status === "below" ? "Retake the quiz" : "Take the quiz"}
          </Link>
        </Button>
      )}
      {s.paths.length > 1 && <span className="text-xs text-muted">Primary on {s.paths.length} paths: each path's quiz counts (a pass on one counts for all).</span>}
    </Card>
  );
}

function ImplCard({ p }: { p: StepsPath }) {
  const quizOk = p.quiz.status === "passed";
  const done = p.impl.passed.length >= p.impl.levels.length;
  const names: Record<number, string> = { 1: "Components", 2: "Assemble", 3: "Train on a subset" };
  return (
    <Card tight data-card="impl" className={quizOk ? undefined : "opacity-60"}>
      <CardHeader
        title="Implementation"
        badges={done ? <Pill tone="good">All levels passed</Pill> : quizOk ? <Pill>{p.impl.passed.length} of {p.impl.levels.length} levels</Pill> : <Pill>{LOCK} After passing the quiz</Pill>}
      />
      <span className="text-xs text-muted">
        This paper is {p.impl.kind === "full" ? "fully" : "partly"} implementable: every level is required. If a level can't be done here (data, a GPU, cost), change the paper's implementability on its path.
      </span>
      <ol className="flex flex-col gap-1 text-[12.5px]">
        {p.impl.levels.map((lv) => (
          <li key={lv} className="flex items-center gap-2">
            <span className="pnum" data-done={p.impl.passed.includes(lv)}>
              {p.impl.passed.includes(lv) ? "✓" : lv}
            </span>
            Level {lv} · {names[lv]}
          </li>
        ))}
      </ol>
      {quizOk && !done && (
        <Button size="sm" variant="primary" className="self-start" asChild>
          <Link to="/paths/$pathId/papers/$nodeId/implement" params={{ pathId: p.path_id, nodeId: p.node_id }} search={{}}>
            Open implementation
          </Link>
        </Button>
      )}
    </Card>
  );
}

function FinishCard({ s, page0 }: { s: Steps; page0: number }) {
  const qc = useQueryClient();
  const toast = useToast((t) => t.show);
  const mark = useMutation({
    mutationFn: (v: boolean) => reader.progress(s.paper_id, { page: page0, finished: v }),
    onSuccess: (r) => {
      toast(r.finished ? "Finished" : "Marked as not finished");
      void qc.invalidateQueries({ queryKey: ["steps", s.paper_id] });
      void qc.invalidateQueries({ queryKey: ["library"] });
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't mark it finished"),
  });
  return (
    <Card tight data-card="finish">
      <CardHeader title="Finish" badges={s.finished ? <Pill tone="good">Finished</Pill> : undefined} />
      {s.finished ? (
        <>
          <span className="text-xs text-muted">Done: the passes, the quiz and implementation.</span>
          <Button size="sm" variant="ghost" className="self-start" onClick={() => mark.mutate(false)} disabled={mark.isPending}>
            Mark not finished
          </Button>
        </>
      ) : (
        <>
          <span className="text-xs text-muted">{s.can_finish ? "Everything's done." : `Still to do: ${s.missing.join(", ")}.`}</span>
          <Button size="sm" variant="primary" className="self-start" onClick={() => mark.mutate(true)} disabled={!s.can_finish || mark.isPending} data-testid="steps-finish">
            <Flag size={13} strokeWidth={2} /> Mark finished
          </Button>
        </>
      )}
    </Card>
  );
}

/** Under the passes: what follows them, for a primary paper. */
export function StepCards({ s, page0 }: { s: Steps; page0: number }) {
  const p = s.paths[0];
  if (!s.primary || !p) return null;
  return (
    <div className="flex flex-col gap-2" data-testid="step-cards">
      <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">Then</span>
      <QuizCard s={s} p={p} />
      {p.impl.required && <ImplCard p={p} />}
      <FinishCard s={s} page0={page0} />
    </div>
  );
}

/** Finish pressed early: what's left, and the way to the next step. */
export function BeforeFinish({ anchor, s, onClose, onGo }: { anchor: Anchor; s: Steps; onClose: () => void; onGo: (card: string) => void }) {
  const card = s.next === "passes" ? "passes" : s.next === "quiz" ? "quiz" : s.next === "impl" ? "impl" : "finish";
  const label = s.next === "passes" ? `Go to pass ${s.passes.next}` : s.next === "quiz" ? "Go to the quiz" : s.next === "impl" ? "Go to implementation" : "Finish";
  return (
    <Popover anchor={anchor} onClose={onClose} label="Before you finish" width={300}>
      <b className="text-[13px]">Before you finish</b>
      <ul className="flex list-disc flex-col gap-0.5 pl-5 text-[13px]" data-testid="before-finish">
        {s.missing.map((m) => (
          <li key={m}>{m}</li>
        ))}
      </ul>
      <Button size="sm" variant="primary" className="self-start" onClick={() => onGo(card)}>
        {label}
      </Button>
    </Popover>
  );
}
