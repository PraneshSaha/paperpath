/** The per-paper stepper (PLAN §12): Read → Quiz → Implement. Implement arrives in M5. */
import { Link } from "@tanstack/react-router";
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
  at: "read" | "quiz";
  quizDone: boolean;
  readDone: boolean;
}) {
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
      <span className="st off" title="Implementation exercises arrive in M5">
        <span className="n">3</span>Implement · M5
      </span>
    </nav>
  );
}
