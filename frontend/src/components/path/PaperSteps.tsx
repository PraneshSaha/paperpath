/** The per-paper stepper (PLAN §12): Read → Quiz → Implement. */
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { impl } from "../../lib/impl";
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
