/** End-of-paper quiz (PLAN §7.1, docs/phases/M4.md §1.1). The key arrives only with the submitted result. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { PaperSteps } from "../../components/path/PaperSteps";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { BusyPill, Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { quiz as api, useNodeQuiz, type Quiz, type QuizQuestion } from "../../lib/learn";
import { cn } from "../../lib/utils";

const pct = (x: number | null | undefined) => `${Math.round((x ?? 0) * 100)}%`;

function PageLink({ q, node }: { q: QuizQuestion; node: Quiz["node"] }) {
  return (
    <Link to="/read/$paperId" params={{ paperId: String(node.paper_id) }} search={{ node: node.id, page: q.page }} className="whitespace-nowrap text-accent hover:underline">
      p.{q.page} →
    </Link>
  );
}

function Question({
  q,
  quiz,
  value,
  onChange,
  onBlur,
}: {
  q: QuizQuestion;
  quiz: Quiz;
  value: string;
  onChange: (v: string) => void;
  onBlur: () => void;
}) {
  const done = quiz.status === "submitted";
  const r = q.result;
  const level = !r ? "" : r.score >= 0.85 ? "good" : r.score > 0 ? "part" : "bad";
  return (
    <Card className="gap-3" data-testid="question" data-kind={q.kind} data-qid={q.id}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="qnum">
          Q{q.n} · {q.kind === "mcq" ? "multiple choice" : "short answer · graded by agent"}
        </span>
        <span className="text-xs text-muted">
          {q.concept ? `${q.concept.name} · ` : ""}page {q.page}
        </span>
      </div>
      <h3 className="text-[15px] font-medium">{q.prompt}</h3>
      {q.kind === "mcq" ? (
        <div className="flex flex-col gap-2" role="radiogroup" aria-label={`Question ${q.n}`}>
          {q.options.map((o, j) => {
            const chosen = value === String(j);
            const cls = done ? (j === q.correct ? "right" : chosen ? "wrong" : "") : chosen ? "on" : "";
            return (
              <label key={j} className={cn("opt", cls)}>
                <input type="radio" name={`q-${q.id}`} checked={chosen} disabled={done} onChange={() => onChange(String(j))} />
                <span>{o}</span>
              </label>
            );
          })}
        </div>
      ) : (
        <textarea
          rows={3}
          value={value}
          disabled={done}
          placeholder="Write 2–4 sentences"
          aria-label={`Answer to question ${q.n}`}
          onChange={(e) => onChange(e.target.value)}
          onBlur={onBlur}
        />
      )}
      {done && r && (
        <div className={cn("fb", level)} data-testid="feedback">
          <b className="tabular-nums">{pct(r.score)}</b> · {r.feedback} <PageLink q={q} node={quiz.node} />
          {q.kind === "short" && q.answer && (
            <div className="mt-1.5 text-[13px] text-muted">
              <b>Model answer.</b> {q.answer}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function Result({ quiz, onRetake, retaking }: { quiz: Quiz; onRetake: () => void; retaking: boolean }) {
  const n = quiz.next;
  const nextOpen = n && n.status !== "locked";
  return (
    <Card className="gap-2" data-testid="quiz-result">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-col gap-1">
          <b>
            {quiz.passed
              ? "Passed."
              : quiz.node.status === "retake"
                ? "Below the pass mark, and this path requires a pass."
                : "Completed, below the pass mark: this paper is marked “needs review”."}
            {n && (nextOpen ? ` ${n.title} is unlocked.` : ` ${n.title} stays locked until you pass.`)}
            {quiz.points ? ` +${Math.round(quiz.points * 10) / 10} focus points.` : ""}
          </b>
          <span className="text-[13px] text-muted">
            {quiz.cards_added
              ? `${quiz.cards_added} missed ${quiz.cards_added === 1 ? "question is" : "questions are"} now review cards.`
              : "No misses, so no new review cards."}
            {quiz.attempts && quiz.attempts > 1 ? ` Attempt ${quiz.attempt} of ${quiz.attempts}.` : ""}
          </span>
        </div>
        <Toolbar>
          <Button onClick={onRetake} disabled={retaking}>
            {retaking ? "Writing new questions…" : "Retake with new questions"}
          </Button>
          <Button asChild>
            <Link to="/paths/$pathId" params={{ pathId: quiz.node.path_id }}>
              Back to path
            </Link>
          </Button>
          {n && nextOpen && (
            <Button asChild variant="primary">
              <Link to="/read/$paperId" params={{ paperId: String(n.paper_id) }} search={{ node: n.id }}>
                Next: {n.title}
              </Link>
            </Button>
          )}
        </Toolbar>
      </div>
    </Card>
  );
}

export function QuizPage() {
  const { pathId, nodeId } = useParams({ from: "/paths/$pathId/papers/$nodeId/quiz" });
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useNodeQuiz(nodeId);
  const quiz = q.data;
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const loaded = useRef<string | null>(null);
  useEffect(() => {
    if (quiz?.id && quiz.status === "ready" && loaded.current !== quiz.id) {
      loaded.current = quiz.id;
      setAnswers(Object.fromEntries(quiz.questions.map((x) => [x.id, x.response ?? ""])));
    }
  }, [quiz]);
  const refresh = (d: Quiz) => {
    qc.setQueryData(["quiz", nodeId], d);
    // the job may finish (and its SSE event arrive) before this response does: read the latest state
    if (d.status === "generating") void qc.invalidateQueries({ queryKey: ["quiz", nodeId] });
    void qc.invalidateQueries({ queryKey: ["path", pathId] });
    void qc.invalidateQueries({ queryKey: ["today"] });
  };
  const start = useMutation({ mutationFn: () => api.start(nodeId), onSuccess: refresh });
  const submit = useMutation({
    mutationFn: () => api.submit(quiz!.id!, answers),
    onSuccess: (d) => {
      refresh(d);
      window.scrollTo({ top: 0 });
      document.querySelector("main")?.scrollTo({ top: 0 });
    },
  });
  const retake = useMutation({
    mutationFn: () => api.retake(quiz!.id!),
    onSuccess: (d) => {
      loaded.current = null;
      setAnswers({});
      refresh(d);
      toast("Writing a new set of questions");
    },
  });
  const persist = (qid: string, v: string) => {
    if (quiz?.id && quiz.status === "ready") void api.answer(quiz.id, qid, v).catch(() => undefined);
  };
  const set = (qq: QuizQuestion, v: string) => {
    setAnswers((a) => ({ ...a, [qq.id]: v }));
    if (qq.kind === "mcq") persist(qq.id, v);
  };
  const unanswered = quiz ? quiz.questions.filter((x) => !(answers[x.id] ?? "").trim()).length : 0;

  return (
    <div className="wrap max-w-[820px]">
      <QueryState pending={q.isPending} error={q.error}>
        {quiz && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs">
                <Link to="/paths" className="crumb">
                  Paths
                </Link>{" "}
                /{" "}
                <Link to="/paths/$pathId" params={{ pathId }} className="crumb">
                  {quiz.node.path_title}
                </Link>{" "}
                / {quiz.node.title}
              </span>
              <PaperSteps pathId={pathId} nodeId={nodeId} paperId={quiz.node.paper_id} at="quiz" quizDone={quiz.status === "submitted"} readDone={quiz.status !== "none"} />
            </div>
            <header className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <span className="label">End-of-paper quiz</span>
                <h1 className="mt-1">{quiz.node.title}</h1>
                <p className="mt-1 text-muted">
                  {quiz.questions.length ? `${quiz.questions.length} questions · ` : ""}
                  <b>{quiz.node.spine ? "required to unlock the next paper" : "required to unlock what branches from it"}</b> · pass mark{" "}
                  {pct(quiz.pass_mark)}
                  {quiz.require_pass ? " (this path requires a pass)" : ""}
                </p>
              </div>
              {quiz.status === "submitted" && (
                <Pill tone={quiz.passed ? "good" : "warn"} className="px-3 py-1 text-[14px]">
                  Score {pct(quiz.score)} · {quiz.passed ? "passed" : "below 70%"}
                </Pill>
              )}
            </header>

            {quiz.status === "none" && (
              <Card dashed className="items-start gap-2">
                {quiz.node.status === "locked" ? (
                  <p className="text-muted">This paper is still locked, so its quiz isn't open yet.</p>
                ) : (
                  <>
                    <p className="text-muted">
                      The quiz is written in the background once you've read 70% of the pages. You can also write it now.
                    </p>
                    <Toolbar>
                      <Button variant="primary" onClick={() => start.mutate()} disabled={start.isPending}>
                        Write the quiz now
                      </Button>
                      <Button asChild>
                        <Link to="/read/$paperId" params={{ paperId: String(quiz.node.paper_id) }} search={{ node: nodeId }}>
                          Keep reading
                        </Link>
                      </Button>
                    </Toolbar>
                    <ErrorText error={start.error} />
                  </>
                )}
              </Card>
            )}
            {quiz.status === "generating" && (
              <Card className="items-start gap-2" data-testid="quiz-generating">
                <BusyPill>Writing your quiz…</BusyPill>
                <p className="text-[13px] text-muted">The model is reading the paper page by page. This page updates by itself when it's ready.</p>
              </Card>
            )}
            {quiz.status === "failed" && (
              <Callout tone="bad" title="The quiz couldn't be written">
                <p>{quiz.error}</p>
                <Button className="mt-2" onClick={() => start.mutate()} disabled={start.isPending}>
                  Retry
                </Button>
              </Callout>
            )}
            {quiz.locked && quiz.status !== "submitted" && (
              <div data-testid="quiz-locked">
                <Callout tone="warn" title="After the five passes">
                  <p>{quiz.locked} It's written and waiting; it opens once your passes are done.</p>
                  <Button className="mt-2 self-start" asChild>
                    <Link to="/read/$paperId" params={{ paperId: String(quiz.node.paper_id) }} search={{ node: nodeId }}>
                      Go to the passes
                    </Link>
                  </Button>
                </Callout>
              </div>
            )}
            {quiz.status === "submitted" && <Result quiz={quiz} onRetake={() => retake.mutate()} retaking={retake.isPending} />}
            <ErrorText error={retake.error} />

            {(quiz.status === "ready" || quiz.status === "submitted") &&
              quiz.questions.map((x) => (
                <Question
                  key={x.id}
                  q={x}
                  quiz={quiz}
                  value={quiz.status === "submitted" ? (x.result?.response ?? "") : (answers[x.id] ?? "")}
                  onChange={(v) => set(x, v)}
                  onBlur={() => persist(x.id, answers[x.id] ?? "")}
                />
              ))}

            {quiz.status === "ready" && !quiz.locked && (
              <div className="flex flex-col items-end gap-2">
                <Toolbar end>
                  <span className="text-xs text-muted">
                    Short answers are graded against a rubric. The answer key stays hidden until you submit.
                    {unanswered ? ` ${unanswered} unanswered.` : ""}
                  </span>
                  <Button variant="primary" onClick={() => submit.mutate()} disabled={submit.isPending}>
                    {submit.isPending ? "Grading…" : "Submit answers"}
                  </Button>
                </Toolbar>
                <ErrorText error={submit.error} />
              </div>
            )}
          </>
        )}
      </QueryState>
    </div>
  );
}
