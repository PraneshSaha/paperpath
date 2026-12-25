/** The score at the top of a pass review thread (docs/phases/M14.md §14.1.5, §14.1.7): the pass out of 10,
 * then per question its 0–4 dots, what holds up (✓, the paper's words on hover), what's off (✗) and what's
 * missing (○), with page chips. Shared by the wide view's thread column and the reader's pass thread. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { answerSavesLanded, passes, usePaperPasses, usePassScore, type PassScoreCard, type ScorePoint, type ScoredQuestion } from "../../lib/passes";
import { ScoreDots } from "../ui/bits";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";

const SEEN = "pp-score-seen:";
/** Scores shown since the page loaded: they stay expanded when the thread remounts (column ↔ drawer). */
const shownNow = new Set<string>();
/** Expanded the first time a score is shown, collapsed on later visits (if storage fails: expanded). */
function firstShow(id: string): boolean {
  if (shownNow.has(id)) return true;
  shownNow.add(id);
  try {
    const before = localStorage.getItem(SEEN + id) === "1";
    localStorage.setItem(SEEN + id, "1");
    return !before;
  } catch {
    return true;
  }
}

/** Score again: wait for any answer save first, so the score sees what's on screen. */
export function useScoreAgain(paperId: number, passNo: number, pathId: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await answerSavesLanded(qc, paperId);
      return passes.score(paperId, passNo, pathId);
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["passes", paperId] }),
  });
}

/**
 * `startedFrom`: the score the thread's review started from (null for older threads, or a review that ran
 * without one). The card shows the pass's latest score; "Rescored since this review started" when that's newer.
 */
export function Scorecard({ paperId, passNo, pathId, startedFrom }: { paperId: number; passNo: number; pathId: string | null; startedFrom: string | null }) {
  const pp = usePaperPasses(paperId, pathId);
  const summary = pp.data?.scores?.[String(passNo)];
  const latestId = summary?.score_id ?? startedFrom;
  const card = usePassScore(latestId);
  const again = useScoreAgain(paperId, passNo, pp.data?.path?.id ?? pathId);
  const grader = pp.data?.grader;
  const c = card.data;
  const [open, setOpen] = useState<boolean | null>(null);
  useEffect(() => {
    if (c?.status === "done") setOpen(firstShow(c.id));
  }, [c?.id, c?.status]);

  if (!pp.data) return null;
  if (grader && !grader.ok && !c)
    return (
      <div className="score" data-testid="scorecard" data-state="no-grader">
        <div className="score-h">
          <span className="text-[12.5px] text-muted">
            Scoring needs a grader model; the review runs without a score.{" "}
            <Link to="/preferences/providers" className="text-accent hover:underline">
              Preferences → AI providers
            </Link>
          </span>
        </div>
      </div>
    );
  if (!latestId)
    return (
      <div className="score" data-testid="scorecard" data-state="none">
        <div className="score-h">
          <span className="text-[12.5px] text-muted">This review has no score.</span>
          <span className="flex-1" />
          <Button size="sm" onClick={() => again.mutate()} disabled={again.isPending || (grader && !grader.ok)} data-testid="score-pass">
            Score this pass
          </Button>
        </div>
        {again.error && (
        <div className="px-3 pb-2">
          <ErrorText error={again.error} />
        </div>
      )}
      </div>
    );
  if (!c) return null;
  if (c.status === "running")
    return (
      <div className="score" data-testid="scorecard" data-state="running" aria-busy>
        <div className="score-h">
          <b className="text-[13.5px]">Scoring your answers…</b>
          <span className="text-xs text-muted">the review starts when this lands</span>
        </div>
        <div className="score-run">
          {c.questions.map((q) => (
            <span key={q.n} className="text-xs text-muted">
              {q.question}
            </span>
          ))}
        </div>
      </div>
    );
  const stale = summary?.score_id === c.id ? summary.stale : c.stale;
  const canAgain = c.status === "failed" || stale;
  const expanded = open ?? true;
  const rescored = !!startedFrom && c.id !== startedFrom;
  return (
    <div className="score" data-testid="scorecard" data-state={c.status} aria-label={`Pass ${passNo} score`}>
      {c.status === "failed" ? (
        <>
          <div className="score-h">
            <b className="text-[13.5px]">No score this time</b>
          </div>
          <div className="score-banner bad" role="note">
            <span>{c.error ?? "Scoring failed."} The discussion works without it.</span>
            <Button size="sm" onClick={() => again.mutate()} disabled={again.isPending} data-testid="score-retry">
              Retry
            </Button>
          </div>
        </>
      ) : (
        <>
          <div className="score-h">
            <span className="score-big" data-testid="score-overall">
              {c.overall == null ? "—" : c.overall.toFixed(1)}
              <small> / 10</small>
            </span>
            <span className="text-xs text-muted">{headline(c)}</span>
            <span className="flex-1" />
            <Button
              size="sm"
              onClick={() => again.mutate()}
              disabled={!canAgain || again.isPending || (grader && !grader.ok)}
              title={canAgain ? undefined : "Answers haven't changed since this score"}
              data-testid="score-again"
            >
              Score again
            </Button>
            <Button size="sm" variant="ghost" aria-expanded={expanded} onClick={() => setOpen(!expanded)} data-testid="score-toggle">
              {expanded ? "Hide details" : "Show details"}
            </Button>
          </div>
          {rescored && <div className="score-banner">Rescored since this review started.</div>}
          {stale && (
            <div className="score-banner" data-testid="score-stale">
              Answers changed since this score.
            </div>
          )}
          {c.older_pdf && <div className="score-banner">Page numbers refer to an earlier version of this PDF.</div>}
          {expanded && (
            <div className="score-b">
              {c.questions.map((q) => (
                <Question key={q.n} q={q} paperId={paperId} />
              ))}
              {c.pass_missing.length > 0 && (
                <div className="score-miss">
                  <h4>What you might be missing</h4>
                  {c.pass_missing.map((p, i) => (
                    <Point key={i} side="missing" p={p} paperId={paperId} />
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}
      {again.error && (
        <div className="px-3 pb-2">
          <ErrorText error={again.error} />
        </div>
      )}
    </div>
  );
}

function headline(c: PassScoreCard): string {
  const own = c.total - (c.scored ?? 0);
  if (own > 0) return `Pass ${c.pass_no} · ${c.scored ?? 0} scored · ${own} not scored (your own experience)`;
  return `Pass ${c.pass_no} · ${c.answered} of ${c.total} answered`;
}

function Question({ q, paperId }: { q: ScoredQuestion; paperId: number }) {
  return (
    <div className="score-q" data-testid="score-question">
      <div className="score-qh">
        {q.score == null ? <span className="score-ns">not scored</span> : <ScoreDots n={q.score} of={4} />}
        <span className="score-qt">{q.question}</span>
        <span className="score-anchor">{q.score == null ? "your own experience" : `${q.score} · ${q.anchor ?? ""}`}</span>
      </div>
      {q.right.map((p, i) => (
        <Point key={`r${i}`} side="right" p={p} paperId={paperId} />
      ))}
      {q.wrong.map((p, i) => (
        <Point key={`w${i}`} side="wrong" p={p} paperId={paperId} />
      ))}
      {q.missing.map((p, i) => (
        <Point key={`m${i}`} side="missing" p={p} paperId={paperId} />
      ))}
    </div>
  );
}

const MARK = { right: "✓", wrong: "✗", missing: "○" } as const;

/** Point text is plain text, never Markdown or links (it's model-written about the learner's answer). */
function Point({ side, p, paperId }: { side: keyof typeof MARK; p: ScorePoint; paperId: number }) {
  return (
    <div className={`score-pt ${side}`} data-testid={`score-${side}`}>
      <span className="mk" aria-label={side}>
        {MARK[side]}
      </span>
      <span className="tx">
        <span>{p.text}</span>
        {p.page != null ? (
          <Link
            to="/read/$paperId"
            params={{ paperId: String(paperId) }}
            search={{ page: p.page + 1 }}
            className="score-page"
            title={p.span ? `From the paper: “${p.span}”` : undefined}
            data-testid="score-page"
          >
            p. {p.page + 1}
          </Link>
        ) : (
          side === "right" && (
            <span className="score-page none" title="No quote found on a page: shown without a page">
              no page
            </span>
          )
        )}
      </span>
    </div>
  );
}
