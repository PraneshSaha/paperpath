/** Daily spaced review on FSRS (PLAN §7.2, docs/phases/M4.md §1.2). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { EmptyState } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { RATINGS, review, type Check, type Rating, type ReviewCard } from "../../lib/learn";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";

const LABEL: Record<Rating, string> = { again: "Again", hard: "Hard", good: "Good", easy: "Easy" };

function when(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const same = d.toDateString() === new Date().toDateString();
  return same ? `today at ${d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}` : d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" });
}

function Flashcard({ card, onDone }: { card: ReviewCard; onDone: (points: number) => void }) {
  const [answer, setAnswer] = useState("");
  const [check, setCheck] = useState<Check | null>(null);
  const [pick, setPick] = useState<Rating | null>(null);
  const reveal = useMutation({
    mutationFn: () => review.check(card.id, answer),
    onSuccess: (c) => {
      setCheck(c);
      setPick(c.suggested);
    },
  });
  const rate = useMutation({
    mutationFn: (r: Rating) => review.rate(card.id, r, answer, check?.score ?? null),
    onSuccess: (r) => onDone(r.points),
  });
  const s = card.source;
  return (
    <Card className="gap-3.5 p-[22px]" data-testid="flashcard" data-card={card.id} data-kind={card.kind}>
      <span className="text-xs text-muted">
        {s.label}
        {s.paper_id && s.page ? (
          <>
            {" · "}
            <Link to="/read/$paperId" params={{ paperId: String(s.paper_id) }} search={{ page: s.page }} className="text-accent hover:underline">
              open p.{s.page}
            </Link>
          </>
        ) : null}
      </span>
      <div className="flash" data-testid="card-front">
        {card.front}
      </div>
      {!check ? (
        <>
          <textarea rows={3} value={answer} onChange={(e) => setAnswer(e.target.value)} placeholder="Answer from memory, then check" aria-label="Your answer" />
          <Toolbar end>
            <span className="text-xs text-muted">Leave it empty if you don't know: that counts as Again.</span>
            <Button variant="primary" onClick={() => reveal.mutate()} disabled={reveal.isPending}>
              {reveal.isPending ? (answer.trim() ? "Grading…" : "Checking…") : "Check answer"}
            </Button>
          </Toolbar>
          <ErrorText error={reveal.error} />
        </>
      ) : (
        <>
          {answer.trim() && <textarea rows={2} disabled value={answer} aria-label="Your answer" />}
          <div className={cn("fb", check.has_back ? "good" : "part")} data-testid="card-back">
            <b>Answer.</b> <span className="whitespace-pre-wrap">{check.back}</span>
          </div>
          <div className="text-xs text-muted" data-testid="grade">
            {check.graded ? `Agent grade: ${Math.round((check.score ?? 0) * 100)}%. ` : ""}
            {check.feedback}
            {check.suggested && (
              <>
                {" "}
                Suggested rating: <b>{LABEL[check.suggested]}</b>.
              </>
            )}
          </div>
          <div className="rate" role="group" aria-label="Rate how well you remembered">
            {RATINGS.map((r) => (
              <button
                key={r}
                type="button"
                className={cn(r === check.suggested && "sugg")}
                aria-pressed={pick === r}
                data-rating={r}
                disabled={rate.isPending}
                onClick={() => {
                  setPick(r);
                  rate.mutate(r);
                }}
              >
                {LABEL[r]}
                <small>{check.intervals[r]}</small>
              </button>
            ))}
          </div>
          <ErrorText error={rate.error} />
        </>
      )}
    </Card>
  );
}

export function ReviewPage() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useQuery({ queryKey: ["review", "due"], queryFn: review.due });
  const [done, setDone] = useState(0);
  const [points, setPoints] = useState(0);
  const [skip, setSkip] = useState<Set<string>>(new Set());
  // a card rated in another tab (or added from the reader) refreshes the queue; the open card stays put
  useSSE(() => void qc.invalidateQueries({ queryKey: ["review"] }), ["review.changed"]);
  const d = q.data;
  const queue = d ? d.cards.filter((c) => !skip.has(c.id)) : [];
  const card = queue[0];
  return (
    <div className="wrap">
      <div className="mx-auto flex w-full max-w-[680px] flex-col gap-4">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <span className="label">Spaced review · FSRS</span>
            <h1 className="mt-1" data-testid="due-count">
              {d ? (queue.length ? `${queue.length} ${queue.length === 1 ? "card" : "cards"} due` : "All done for today") : "Review"}
            </h1>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {done > 0 && (
              <Pill tone="good">
                {done} reviewed · +{points} pts
              </Pill>
            )}
            <Pill>+0.5 pts per card</Pill>
          </div>
        </header>
        <QueryState pending={q.isPending} error={q.error}>
          {card ? (
            <Flashcard
              key={card.id}
              card={card}
              onDone={(p) => {
                setDone((n) => n + 1);
                setPoints((x) => x + p);
                setSkip((s) => new Set(s).add(card.id));
                if (queue.length === 1) toast("Review done for today");
                void qc.invalidateQueries({ queryKey: ["review"] });
                void qc.invalidateQueries({ queryKey: ["today"] });
              }}
            />
          ) : (
            d && (
              <EmptyState title={d.total ? "Nothing due right now" : "No review cards yet"}>
                {d.total
                  ? `${d.total} ${d.total === 1 ? "card is" : "cards are"} scheduled. The next one is due ${when(d.next_due)}.`
                  : "Cards appear as you go: missed quiz questions, Confusing highlights, and anything you add with Add to review in the reader."}
              </EmptyState>
            )
          )}
        </QueryState>
        <p className="text-xs text-muted">
          Cards come from missed quiz questions, Confusing highlights, and anything you add with <b>Add to review</b> in the reader. Each
          rating also updates that concept's mastery on the concept map.
        </p>
      </div>
    </div>
  );
}
