/** A primary paper's five passes, wide (docs/phases/M7.md §7.2, §7.8, §7.9): a rail of the five passes, the chosen
 * one beside it, and a pass review (Discuss) beside that or in a drawer. The same parts as the reader's Passes tab, so the answers are the same answers; the same
 * lock rule (passOrder.ts): on a primary paper a pass opens once the one before it is done. */
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { ArrowLeft, Download, ExternalLink, X } from "lucide-react";
import { DimensionsEditor, PassActions, PassBody, showAnswerBox, useOpenPassThreadInReader, type OpenReview } from "../../components/path/Passes";
import { ScoreBadge, scoreWords } from "../../components/path/Scorecard";
import { BackBar } from "../../components/ui/bits";
import { isPassLocked, shownPass } from "../../components/path/passOrder";
import { PassDots, PrimaryControl } from "../../components/path/Primary";
import { PrimarySteps } from "../../components/path/PaperSteps";
import { ChooseMechanism, Pass4Code } from "../../components/path/Pass4";
import { ReproduceCard, ReproduceChip, showReproduceCard } from "../../components/path/Reproduce";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader } from "../../components/ui/card";
import { Drawer } from "../../components/ui/drawer";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { ApiError } from "../../lib/api";
import type { AnswerRef } from "../../lib/answerRefs";
import { passes, passOf, usePaperPasses, type PaperPasses } from "../../lib/passes";
import { qa, type Thread } from "../../lib/qa";
import { useSteps } from "../../lib/steps";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { cn } from "../../lib/utils";
import { keepEscInThreadHeader, ThreadView } from "../reader/ask";
import { useReader } from "../reader/store";
import { PassTimeline, paperTimeLine } from "../../components/speed/PassTimeline";
import { useFocusOn } from "../../lib/focusBeat";
import { formatSpan } from "../../lib/speed";

const STATE_WORD = { done: "done", started: "started", open: "open" } as const;

export function PassesPage() {
  const { paperId } = useParams({ from: "/read/$paperId/passes" });
  const { path, pass, thread, about, answer_n } = useSearch({ from: "/read/$paperId/passes" });
  const navigate = useNavigate({ from: "/read/$paperId/passes" });
  const id = Number(paperId);
  const q = usePaperPasses(id, path ?? null, true);
  useFocusOn({ paper_id: id }); // answers and pass reviews here count as the current pass's time (M15)
  const steps = useSteps(id, path ?? null);
  const d = q.data;
  // the lock rule needs to know whether the paper is primary: wait for it rather than show a pass that locks
  const inOrder = Boolean(steps.data?.primary);
  // pass 2 asked for while still locked (the path's Comparison: "edit dimensions"): the path's dimensions can be
  // set before pass 1 is done, so show the editor without pass 2's answers
  const dimsOnly = Boolean(d?.path && pass === 2 && isPassLocked(d.strip, 2, inOrder));
  const shown = d ? (dimsOnly ? 2 : shownPass(d.strip, inOrder, pass)) : 1;
  const ready = Boolean(d) && !steps.isPending;
  // the shown pass goes into the URL, so marking it done keeps it on screen (the rail replaces, so Back leaves
  // the page rather than stepping through passes)
  useEffect(() => {
    if (ready && pass !== shown) void navigate({ search: (s) => ({ ...s, pass: shown }), replace: true });
  }, [ready, pass, shown]);
  const pick = (n: number) => void navigate({ search: (s) => ({ ...s, pass: n }), replace: true });
  // Discuss (§7.9): the review opens here, beside the pass; its run is tracked without moving the reader's panel
  const openReview: OpenReview = (threadId, runId, n) => {
    useReader.getState().trackRun(threadId, { runId });
    void navigate({ search: (s) => ({ ...s, thread: threadId, about: n }), replace: true });
  };
  const closeReview = () => {
    setDrawerAside(false);
    void navigate({ search: ({ thread: _t, about: _a, answer_n: _n, ...s }) => s, replace: true });
  };
  const wide = useMediaQuery("(min-width: 1200px)");
  const column = useRef<HTMLElement>(null);
  const review = useReviewThread(thread, id, closeReview);
  // an answer chip in the phone drawer: the drawer steps aside (the thread stays in the URL) until "Back"
  const [drawerAside, setDrawerAside] = useState(false);
  const onAnswerRef = (ref: AnswerRef, t: Thread) => {
    if (!wide) setDrawerAside(true);
    if (ref.kind === "pass") {
      if (t.pass_no) pick(t.pass_no);
      return;
    }
    void navigate({ search: (s) => ({ ...s, answer_n: ref.ns[0] }), replace: true });
  };
  useShowAnswer(review, answer_n, id, shown, pick, wide, () => void navigate({ search: ({ answer_n: _n, ...s }) => s, replace: true }));
  // the pass the open review is about: the thread's own once loaded (the URL's `about` until then)
  const reviewPass = review?.pass_no ?? about;
  // ✕ in the column: back to the pass's Discuss button (the drawer gives focus back itself)
  const closeColumn = () => {
    closeReview();
    requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-testid=discuss-${shown}]`)?.focus());
  };
  const showReview = () => {
    const el = column.current ?? document.querySelector<HTMLElement>("[role=dialog] [data-testid=wide-discussion]");
    el?.scrollIntoView({ block: "nearest" });
    el?.querySelector<HTMLElement>("textarea")?.focus();
  };
  return (
    <div className="wrap">
      <QueryState pending={q.isPending || steps.isPending} error={q.error}>
        {d && (
          <>
            <header className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 flex-col items-start gap-1">
                <Button variant="ghost" size="sm" asChild>
                  <Link to="/read/$paperId" params={{ paperId }}>
                    <ArrowLeft size={15} strokeWidth={1.6} /> Back to the paper
                  </Link>
                </Button>
                <h1 className="font-paper" data-testid="passes-title">
                  {d.title}
                </h1>
                <span className="flex flex-wrap items-center gap-x-2 text-[13px] text-muted">
                  <span className="inline-flex items-center gap-2 whitespace-nowrap">
                    Five passes <PassDots strip={d.strip} />
                  </span>
                  {d.path && <> · dimensions of “{d.path.title}”</>}
                </span>
                {steps.data?.primary && (
                  <span className="stepsrow">
                    <PrimarySteps s={steps.data} at="read" />
                    <ReproduceChip status={steps.data.reproduce.status} paperId={id} onClick={showReproduceCard} />
                  </span>
                )}
                {d.time && (
                  <span className="text-[13px] tabular-nums text-muted" data-testid="paper-time">
                    {paperTimeLine(d.time)}
                  </span>
                )}
              </div>
              {d.path && <PrimaryControl pathId={d.path.id} paperId={id} state={d.path.state} />}
            </header>
            {!d.path && <Callout>This paper isn't on a path you've marked it primary on, so Pass 2 has no dimensions yet. The other passes work anyway.</Callout>}
            {thread && !wide && drawerAside && (
              <BackBar onBack={() => setDrawerAside(false)} testId="back-to-discussion" className="z-10 rounded-[var(--radius-control)]">
                Back to the discussion
              </BackBar>
            )}
            <div className={cn("grid items-start gap-4 min-[761px]:grid-cols-[230px_minmax(0,1fr)]", thread && wide && "min-[1200px]:grid-cols-[230px_minmax(0,1fr)_minmax(300px,0.7fr)]")}>
              {/* the Reproduce card sits under the rail; narrow, after the pass card (the wrapper dissolves) */}
              <div className="flex min-w-0 flex-col gap-3 max-[760px]:contents">
                <PassRail data={d} shown={shown} inOrder={inOrder} onPick={pick} />
                <div className="max-[760px]:order-last">
                  <ReproduceCard paperId={id} title={d.title} pathId={d.path?.id ?? path ?? null} />
                </div>
              </div>
              <div className="flex min-w-0 flex-col gap-4">
                {d.time && <PassTimeline time={d.time} />}
                <PassCard key={shown} data={d} n={shown} dimsOnly={dimsOnly} onDiscuss={openReview} onShowReview={thread && reviewPass === shown ? showReview : undefined} />
              </div>
              {thread && wide && (
                <aside ref={column} aria-label="Discussion" data-testid="wide-discussion" className="sticky top-3 flex max-h-[calc(100vh-24px)] min-w-0 flex-col rounded-[var(--radius-card)] border border-line bg-surface shadow-[var(--shadow)]">
                  <div className="flex items-center gap-1 border-b border-line px-3 py-2">
                    <h2 className="min-w-0 flex-1 truncate text-[13.5px]">{reviewTitle(d, reviewPass)}</h2>
                    <OpenInReader paperId={id} thread={thread} />
                    <Button size="sm" variant="ghost" aria-label="Close discussion" onClick={closeColumn}>
                      <X size={15} strokeWidth={1.7} />
                    </Button>
                  </div>
                  <div className="flex min-h-0 flex-1 flex-col p-3">
                    <Review paperId={id} thread={thread} onClose={closeReview} onAnswerRef={onAnswerRef} />
                  </div>
                </aside>
              )}
            </div>
            {thread && !wide && !drawerAside && (
              <Drawer open onOpenChange={(v) => !v && closeReview()} onEscapeKeyDown={keepEscInThreadHeader} title={reviewTitle(d, reviewPass)} footer={<OpenInReader paperId={id} thread={thread} />}>
                <div className="flex min-h-[60vh] flex-1 flex-col" data-testid="wide-discussion">
                  <Review paperId={id} thread={thread} onClose={closeReview} onAnswerRef={onAnswerRef} />
                </div>
              </Drawer>
            )}
          </>
        )}
      </QueryState>
    </div>
  );
}

/** The five passes: number or ✓, title, state; locked ones disabled with "After pass N". Narrow: a row of
 * numbered chips (the title stays as each chip's accessible name). */
function PassRail({ data, shown, inOrder, onPick }: { data: PaperPasses; shown: number; inOrder: boolean; onPick: (n: number) => void }) {
  return (
    <nav
      aria-label="Passes"
      data-testid="pass-rail"
      className="flex flex-col gap-1 rounded-[var(--radius-card)] border border-line bg-surface p-2 min-[761px]:sticky min-[761px]:top-3 max-[760px]:flex-row max-[760px]:overflow-x-auto"
    >
      {data.passes.map((ps, i) => {
        const n = i + 1;
        const st = data.strip[i];
        const locked = isPassLocked(data.strip, n, inOrder);
        const score = data.scores?.[String(n)];
        const time = data.time?.passes;
        return (
          <button
            key={ps.key}
            type="button"
            aria-disabled={locked || undefined}
            aria-current={n === shown ? "page" : undefined}
            aria-label={`Pass ${n}: ${ps.title}, ${locked ? `after pass ${n - 1}` : STATE_WORD[st]}${score?.overall != null ? `, ${scoreWords(score)}` : ""}`}
            title={locked ? `After pass ${n - 1}` : ps.title}
            data-testid={`rail-${n}`}
            onClick={() => !locked && onPick(n)}
            className={cn(
              "flex shrink-0 items-center gap-2 rounded-[var(--radius-control)] px-2 py-[7px] text-left text-[13px] hover:bg-surface-2",
              locked && "cursor-default opacity-55 hover:bg-transparent",
              n === shown && "bg-accent-weak font-semibold text-accent hover:bg-accent-weak",
            )}
          >
            <span className="pnum" data-done={st === "done"}>
              {st === "done" ? "✓" : n}
            </span>
            <span className="min-w-0 flex-1 max-[760px]:hidden">{ps.title}</span>
            {locked && <span className="text-[11.5px] text-muted max-[760px]:hidden">After pass {n - 1}</span>}
            <ScoreBadge s={score} n={n} />
            {time?.[i]?.active_s ? <span className="sp-rail-time">{formatSpan(time[i].active_s)}</span> : null}
          </button>
        );
      })}
    </nav>
  );
}

/** One pass: the same parts as the reader's accordion. Pass 2 edits the path's dimensions; pass 5 exports. */
function PassCard({ data, n, dimsOnly, onDiscuss, onShowReview }: { data: PaperPasses; n: number; dimsOnly: boolean; onDiscuss: OpenReview; onShowReview?: () => void }) {
  const toast = useToast((s) => s.show);
  const notes = useMutation({ mutationFn: () => passes.saveNotes(data.paper_id), onSuccess: (name) => toast(`Saved ${name}`), onError: (e) => toast(e.message) });
  const ps = data.passes[n - 1];
  const st = data.strip[n - 1];
  if (!ps) return null;
  const critique = ps.key === "p5";
  return (
    <Card className="flex min-w-0 flex-col gap-3" data-testid={`wide-p${n}`}>
      <CardHeader
        title={<h2>{`Pass ${n} · ${ps.title}`}</h2>}
        actions={
          <span className="flex flex-wrap items-center gap-1.5">
            {ps.dimensions && data.path && <Pill>{data.path.title}</Pill>}
            <Pill tone={st === "done" ? "good" : st === "started" ? "acc" : "neutral"}>{STATE_WORD[st]}</Pill>
          </span>
        }
      />
      <span className="text-xs text-muted">{ps.hint}</span>
      {critique && <span className="text-xs text-muted">Select a line in an answer to send it to your question bank.</span>}
      {dimsOnly && <Callout>Pass 2 opens once pass 1 is done. You can set this path's dimensions now; the answers come with pass 2.</Callout>}
      {ps.key === "p4" && !dimsOnly && <ChooseMechanism data={data} />}
      {ps.dimensions && data.path ? <DimensionsEditor data={data} answers={!dimsOnly} /> : <PassBody data={data} ps={ps} />}
      {ps.key === "p4" && !dimsOnly && <Pass4Code data={data} />}
      {!dimsOnly && <div className="flex flex-wrap items-start justify-between gap-2">
        <PassActions data={data} n={n} discussLabel={critique ? "Discuss the critique" : undefined} onDiscuss={onDiscuss} onShowReview={onShowReview} />
        {critique && (
          <Button size="sm" onClick={() => notes.mutate()} disabled={notes.isPending} data-testid="notes-export">
            <Download size={14} strokeWidth={1.6} /> Export Markdown
          </Button>
        )}
      </div>}
    </Card>
  );
}

/** "Discussing pass N · <title>" (the thread's pass; "this paper's passes" until it's known). */
function reviewTitle(d: PaperPasses, n?: number | null): string {
  const ps = n ? d.passes[n - 1] : undefined;
  return ps ? `Discussing pass ${n} · ${ps.title}` : "Discussing this paper's passes";
}

/** The review open in the URL, checked: a thread that no longer exists (deleted elsewhere, an old bookmark) or
 * belongs to another paper (a hand-edited URL) closes with a note rather than showing a dead or foreign thread.
 * The same query as ThreadView's, so it's one request. */
function useReviewThread(thread: string | undefined, paperId: number, close: () => void) {
  const toast = useToast((s) => s.show);
  const q = useQuery({ queryKey: ["thread", thread], queryFn: () => qa.thread(thread!), enabled: Boolean(thread) });
  const gone = q.error instanceof ApiError && q.error.status === 404;
  const foreign = Boolean(q.data && q.data.paper_id !== paperId);
  useEffect(() => {
    if (!thread || !(gone || foreign)) return;
    toast(gone ? "That discussion no longer exists" : "That discussion belongs to another paper");
    close();
  }, [thread, gone, foreign]);
  return thread && q.data && !foreign ? q.data : undefined;
}

/** An answer chip (M14 §14.1.8), from a chip here or the reader's "Open in the wide view" (`answer_n`): show
 * that answer's pass, then scroll its box into view and flash it; focus it only beside the column (on a phone
 * the keyboard would open). Then `answer_n` leaves the URL. */
function useShowAnswer(review: Thread | undefined, n: number | undefined, paperId: number, shown: number, pick: (n: number) => void, focus: boolean, done: () => void) {
  const key = n && review ? review.review_items.find((i) => i.n === n && !i.removed)?.key : undefined;
  useEffect(() => {
    if (!n || !review) return;
    if (!key) return done(); // removed, or not this thread's number
    const target = passOf(key);
    if (target !== shown) return pick(target); // runs again once that pass is on screen
    const t = setTimeout(() => {
      showAnswerBox(paperId, key, focus);
      done();
    }, 60);
    return () => clearTimeout(t);
  }, [n, key, shown, review?.id]);
}

/** The reader's thread view, in the wide view: page links open the reader at that page; deleting closes it. */
function Review({ paperId, thread, onClose, onAnswerRef }: { paperId: number; thread: string; onClose: () => void; onAnswerRef: (ref: AnswerRef, t: Thread) => void }) {
  const navigate = useNavigate();
  return (
    <ThreadView
      key={thread}
      id={thread}
      paperId={paperId}
      hideBack
      onBack={onClose}
      onRun={(id, run) => useReader.getState().trackRun(id, run)}
      onAnswerRef={onAnswerRef}
      onJumpPage={(page0) => void navigate({ to: "/read/$paperId", params: { paperId: String(paperId) }, search: { page: page0 + 1 } })}
    />
  );
}

/** Take the review to the reader (the old behaviour): the reader with the thread in its Passes tab. */
function OpenInReader({ paperId, thread }: { paperId: number; thread: string }) {
  const inReader = useOpenPassThreadInReader();
  return (
    <Button size="sm" variant="ghost" data-testid="review-in-reader" title="Take this thread to the reader" onClick={() => inReader(paperId, thread)}>
      Open in the reader <ExternalLink size={13} strokeWidth={1.7} />
    </Button>
  );
}
