/** The per-paper stepper (PLAN §12): Read → Quiz → Implement; for a primary paper (M10a), the steps it must
 * follow: Passes → Quiz → Implement → Finish, each unlocking the next (the server's rule, lib/steps). */
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Flag, Lock } from "lucide-react";
import { impl } from "../../lib/impl";
import { useSteps, type Steps } from "../../lib/steps";
import { cn } from "../../lib/utils";

export function PaperSteps({
  pathId,
  nodeId,
  paperId,
  at,
  quizDone,
  readDone,
}: {
  pathId: string;
  nodeId: string;
  paperId: number;
  at: "read" | "quiz" | "impl";
  quizDone: boolean;
  readDone: boolean;
}) {
  const s = useSteps(paperId, pathId).data;
  if (s?.primary) return <PrimarySteps s={s} at={at} />;
  return (
    <nav className="psteps" aria-label="Paper steps">
      <Link to="/read/$paperId" params={{ paperId: String(paperId) }} search={{ node: nodeId }} className={cn(at === "read" ? "on" : readDone && "done")} aria-current={at === "read" ? "step" : undefined}>
        <span className="n">{at !== "read" && readDone ? "✓" : 1}</span>Read
      </Link>
      <span className="arr" aria-hidden>
        ›
      </span>
      <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId, nodeId }} className={cn(at === "quiz" ? "on" : quizDone && "done")} aria-current={at === "quiz" ? "step" : undefined}>
        <span className="n">{at !== "quiz" && quizDone ? "✓" : 2}</span>Quiz
      </Link>
      <span className="arr" aria-hidden>
        ›
      </span>
      <ImplementStep pathId={pathId} nodeId={nodeId} at={at} />
    </nav>
  );
}

export type StepId = "passes" | "quiz" | "impl" | "finish";

const LOCK = <Lock size={11} strokeWidth={2} />;

/** A primary paper's steps. In the reader `onStep` handles each step (open the Passes tab at that card, the
 * "before you finish" list); elsewhere the steps are links. */
export function PrimarySteps({ s, at, onStep }: { s: Steps; at: "read" | "quiz" | "impl"; onStep?: (step: StepId, el: HTMLElement) => void }) {
  const p = s.paths[0];
  const passesOk = s.passes.next === null;
  const quizOk = p?.quiz.status === "passed";
  const implOk = !p || p.impl.passed.length >= p.impl.levels.length;
  const cls = (id: StepId, ok: boolean, locked: boolean) => cn("st", ok ? "done" : s.next === id ? "on" : locked && "off");
  const quizTitle = p?.quiz.status === "waiting" ? "Unlocks when the path reaches this paper" : passesOk ? (quizOk ? "Quiz passed" : "Take the quiz (70% to pass)") : "Unlocks after the five passes";
  const implTitle = !p?.impl.required ? "Nothing to implement for this paper" : quizOk ? "Implement it: every level is required" : "Unlocks after passing the quiz";
  const finishTitle = s.finished ? "Finished" : s.can_finish ? "Mark finished" : "Finish after the passes, the quiz and implementation";
  const step = (id: StepId, className: string, title: string, body: React.ReactNode, to: React.ReactNode) =>
    onStep ? (
      <button type="button" className={className} title={title} data-step={id} aria-current={s.next === id ? "step" : undefined} onClick={(e) => onStep(id, e.currentTarget)}>
        {body}
      </button>
    ) : (
      to
    );
  const pathSearch = p ? { node: p.node_id } : {};
  return (
    <nav className="psteps primary" aria-label="Path steps for this paper" data-testid="primary-steps" data-next={s.next}>
      {step(
        "passes",
        cls("passes", passesOk, false),
        "The five passes",
        <>
          {passesOk ? <span className="n">✓</span> : <Dots strip={s.passes.strip} />}Passes {s.passes.done}/5
        </>,
        <Link to="/read/$paperId" params={{ paperId: String(s.paper_id) }} search={pathSearch} className={cls("passes", passesOk, false)} title="The five passes" data-step="passes">
          {passesOk ? <span className="n">✓</span> : <Dots strip={s.passes.strip} />}Passes {s.passes.done}/5
        </Link>,
      )}
      <span className="arr" aria-hidden>
        ›
      </span>
      {p &&
        step(
          "quiz",
          cn(cls("quiz", quizOk, !passesOk), at === "quiz" && "on"),
          quizTitle,
          <>
            <span className="n">{quizOk ? "✓" : passesOk && p.quiz.status !== "waiting" ? "?" : LOCK}</span>Quiz{p.quiz.score != null && !quizOk ? ` ${Math.round(p.quiz.score * 100)}%` : ""}
          </>,
          <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId: p.path_id, nodeId: p.node_id }} className={cn(cls("quiz", quizOk, !passesOk), at === "quiz" && "on")} title={quizTitle} data-step="quiz">
            <span className="n">{quizOk ? "✓" : passesOk && p.quiz.status !== "waiting" ? "?" : LOCK}</span>Quiz
          </Link>,
        )}
      {p?.impl.required && (
        <>
          <span className="arr" aria-hidden>
            ›
          </span>
          {step(
            "impl",
            cn(cls("impl", implOk, !quizOk), at === "impl" && "on"),
            implTitle,
            <>
              <span className="n">{implOk ? "✓" : quizOk ? "3" : LOCK}</span>Implement {p.impl.passed.length}/{p.impl.levels.length}
            </>,
            <Link to="/paths/$pathId/papers/$nodeId/implement" params={{ pathId: p.path_id, nodeId: p.node_id }} search={{}} className={cn(cls("impl", implOk, !quizOk), at === "impl" && "on")} title={implTitle} data-step="impl">
              <span className="n">{implOk ? "✓" : quizOk ? "3" : LOCK}</span>Implement {p.impl.passed.length}/{p.impl.levels.length}
            </Link>,
          )}
        </>
      )}
      <span className="arr" aria-hidden>
        ›
      </span>
      {step(
        "finish",
        cls("finish", s.finished, !s.can_finish),
        finishTitle,
        <>
          <span className="n">{s.finished ? "✓" : <Flag size={10} strokeWidth={2.2} />}</span>
          {s.finished ? "Finished" : "Finish"}
        </>,
        <Link to="/read/$paperId" params={{ paperId: String(s.paper_id) }} search={pathSearch} className={cls("finish", s.finished, !s.can_finish)} title={finishTitle} data-step="finish">
          <span className="n">{s.finished ? "✓" : <Flag size={10} strokeWidth={2.2} />}</span>
          {s.finished ? "Finished" : "Finish"}
        </Link>,
      )}
    </nav>
  );
}

/** The five passes as dots: done, started (half), open. */
export function Dots({ strip }: { strip: string[] }) {
  return (
    <span className="pdots" aria-hidden>
      {strip.map((d, i) => (
        <span key={i} className="pdot" data-state={d} />
      ))}
    </span>
  );
}

/** Implement is optional and never gates the path; papers with nothing to implement show it disabled. */
function ImplementStep({ pathId, nodeId, at }: { pathId: string; nodeId: string; at: "read" | "quiz" | "impl" }) {
  const q = useQuery({ queryKey: ["impl", "node", nodeId], queryFn: () => impl.node(nodeId), staleTime: 30_000 });
  const n = q.data;
  const passed = n?.levels.some((l) => l.state?.passed) ?? false;
  if (n && n.implementability === "none")
    return (
      <span className="st off" title="This paper has nothing to implement on its own" data-testid="step-impl" data-enabled="false">
        <span className="n">3</span>Implement
      </span>
    );
  return (
    <Link
      to="/paths/$pathId/papers/$nodeId/implement"
      params={{ pathId, nodeId }}
      search={{}}
      className={cn(at === "impl" ? "on" : passed && "done")}
      aria-current={at === "impl" ? "step" : undefined}
      data-testid="step-impl"
      data-enabled="true"
    >
      <span className="n">{at !== "impl" && passed ? "✓" : 3}</span>Implement
    </Link>
  );
}
