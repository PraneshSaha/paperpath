/**
 * The open-problems stage: the last stage of a path (PLAN §7.3, docs/phases/M6.md §1.4–1.5). You say what
 * is still unsolved and why; a Socratic opponent pushes back for a few turns; then an assessment, and the
 * sourced list of open problems is revealed. Extend… turns any problem into a new path.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { Markdown } from "../../components/ai/markdown";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader, Label } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { BusyPill, Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { bank } from "../../lib/passes";
import { openProblems, RUBRIC, useOpponentStream, useStage, type Assessment, type OpenProblem, type Session, type Stage } from "../../lib/openProblems";

export function OpenProblemsPage() {
  const { pathId } = useParams({ from: "/paths/$pathId/open-problems" });
  const q = useStage(pathId);
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {q.data && <StageView st={q.data} />}
    </QueryState>
  );
}

function StageView({ st }: { st: Stage }) {
  const s = st.session;
  const [fresh, setFresh] = useState(false);
  const showStart = !s || fresh;
  return (
    <div className="wrap max-w-[960px]">
      <header className="flex flex-col gap-1">
        <span className="text-xs text-muted">
          <Link to="/paths/$pathId" params={{ pathId: st.path_id }} className="text-accent hover:underline">
            {st.title}
          </Link>{" "}
          / last stage
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <h1>Open problems</h1>
          {s?.status === "assessed" && s.points_awarded > 0 && <Pill tone="good">+{s.points_awarded} points</Pill>}
        </div>
        <p className="text-muted">
          What is still unsolved in this field, and why? Argue it out with a Socratic opponent, then compare your map with the problems the
          papers themselves name.
        </p>
      </header>

      {!st.unlocked ? (
        <Callout tone="info" title="Opens when the spine is done">
          {st.spine_left} of {st.spine_total} spine papers still need their quiz{st.next_title ? <> — next: “{st.next_title}”</> : null}. The open
          problems are gathered in the background meanwhile.
        </Callout>
      ) : st.mining.status !== "ready" && showStart ? (
        <Mining st={st} />
      ) : showStart ? (
        <StartForm st={st} onStarted={() => setFresh(false)} />
      ) : (
        s && <Debate st={st} s={s} onAgain={() => setFresh(true)} />
      )}

      {st.problems.length > 0 && <Reveal st={st} missed={s?.assessment?.missed ?? []} />}
    </div>
  );
}

function Mining({ st }: { st: Stage }) {
  const qc = useQueryClient();
  const retry = useMutation({ mutationFn: () => openProblems.mine(st.path_id), onSuccess: () => void qc.invalidateQueries({ queryKey: ["open-problems", st.path_id] }) });
  if (st.mining.status === "failed")
    return (
      <Callout tone="bad" title="Couldn't gather the open problems">
        <div className="flex flex-col gap-2">
          <span>{st.mining.error}</span>
          <Toolbar>
            <Button size="sm" onClick={() => retry.mutate()} disabled={retry.isPending} data-testid="op-retry">
              Try again
            </Button>
          </Toolbar>
          <ErrorText error={retry.error} />
        </div>
      </Callout>
    );
  return (
    <Card>
      <BusyPill>Reading the frontier and survey papers for open problems…</BusyPill>
      {st.mining.status == null && (
        <Button size="sm" onClick={() => retry.mutate()} disabled={retry.isPending} className="self-start">
          Gather them now
        </Button>
      )}
    </Card>
  );
}

function StartForm({ st, onStarted }: { st: Stage; onStarted: () => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const start = useMutation({
    mutationFn: () => openProblems.start(st.path_id, text),
    onSuccess: () => {
      setText("");
      onStarted();
      void qc.invalidateQueries({ queryKey: ["open-problems", st.path_id] });
    },
  });
  const short = text.trim().length < 40;
  return (
    <Card data-testid="op-start">
      <Label>Your answer</Label>
      <p className="text-[15px] font-medium">{st.prompt}</p>
      <p className="text-[13px] text-muted">
        From what you've read, not from a search. Name a few problems and say what makes each one hard. Being unsure is fine; say so.
      </p>
      <textarea
        aria-label="Your answer"
        rows={7}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="I think the main unsolved problems are…"
        data-testid="op-answer"
      />
      <ErrorText error={start.error} />
      <Toolbar>
        <Button variant="primary" onClick={() => start.mutate()} disabled={short || start.isPending} title={short ? "Write a few sentences first" : undefined} data-testid="op-submit">
          {start.isPending ? "Starting…" : "Start the debate"}
        </Button>
        <span className="text-[12.5px] text-muted">
          {st.min_turns}–{st.max_turns} turns, then an assessment · 15 points the first time
        </span>
      </Toolbar>
    </Card>
  );
}

function Debate({ st, s, onAgain }: { st: Stage; s: Session; onAgain: () => void }) {
  const qc = useQueryClient();
  const live = useOpponentStream(s);
  const [reply, setReply] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["open-problems", st.path_id] });
  const send = useMutation({
    mutationFn: () => openProblems.reply(s.id, reply),
    onSuccess: () => {
      setReply("");
      live.clearError();
      refresh();
    },
  });
  const done = useMutation({ mutationFn: () => openProblems.done(s.id), onSuccess: refresh });
  const stop = useMutation({ mutationFn: () => openProblems.stop(s.id), onSuccess: refresh });
  const again = useMutation({
    mutationFn: () => openProblems.again(s.id),
    onSuccess: () => {
      live.clearError();
      refresh();
    },
  });
  const thinking =
    s.status === "debating" && (s.running || send.isPending || again.isPending || Boolean(live.text)) && !live.error && !live.stopped;
  // the learner's last message has no answer: the opponent was stopped, failed, or PaperPath closed mid-turn
  const unanswered = s.status === "debating" && s.transcript.at(-1)?.who === "learner" && !thinking;
  useEffect(() => {
    // a block body: newer browsers return a promise from scrollIntoView, which must not become the cleanup
    end.current?.scrollIntoView({ block: "nearest" });
  }, [s.transcript.length, live.text]);
  const canEnd = s.turns >= 1;
  return (
    <div className="flex flex-col gap-4">
      <div className="debate" aria-live="polite" data-testid="debate">
        {s.transcript.map((t, i) => (
          <div key={i} className={t.who === "learner" ? "turn me" : "turn"} data-testid={t.who === "learner" ? "turn-me" : "turn-opponent"}>
            <span className="turn-who">{t.who === "learner" ? "You" : "Opponent"}</span>
            <div className="turn-body">{t.who === "learner" ? t.text : <Markdown>{t.text}</Markdown>}</div>
          </div>
        ))}
        {live.text && (
          <div className="turn" data-testid="turn-streaming">
            <span className="turn-who">Opponent</span>
            <div className="turn-body">
              <Markdown>{live.text}</Markdown>
            </div>
          </div>
        )}
        {thinking && !live.text && <BusyPill>The opponent is thinking…</BusyPill>}
        <div ref={end} />
      </div>
      {live.error && (
        <Callout tone="bad" title="The opponent couldn't answer">
          {live.error}
        </Callout>
      )}
      {live.stopped && !live.error && (
        <div data-testid="op-stopped">
          <Callout tone="warn">You stopped the opponent. That turn wasn't saved and doesn't count. Ask again, or add to your reply.</Callout>
        </div>
      )}

      {s.status === "debating" && (
        <Card>
          <textarea
            aria-label="Your reply"
            rows={4}
            value={reply}
            onChange={(e) => setReply(e.target.value)}
            disabled={thinking}
            placeholder={thinking ? "Wait for the opponent…" : "Answer the challenge, concede a point, or push back."}
            data-testid="op-reply"
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && reply.trim() && !thinking) send.mutate();
            }}
          />
          <ErrorText error={send.error ?? done.error ?? again.error ?? stop.error} />
          <Toolbar>
            {thinking ? (
              <Button variant="primary" onClick={() => stop.mutate()} disabled={stop.isPending} data-testid="op-stop">
                Stop
              </Button>
            ) : (
              <Button variant="primary" onClick={() => send.mutate()} disabled={!reply.trim()} data-testid="op-send">
                Reply
              </Button>
            )}
            {unanswered && (
              <Button onClick={() => again.mutate()} disabled={again.isPending} data-testid="op-again">
                Ask again
              </Button>
            )}
            <Button onClick={() => done.mutate()} disabled={!canEnd || thinking || done.isPending} title={canEnd ? undefined : "Answer at least once first"} data-testid="op-done">
              I'm done
            </Button>
            <span className="text-[12.5px] tabular-nums text-muted">
              Turn {s.turns} of at most {st.max_turns}
              {s.turns < st.min_turns ? ` · a good debate runs at least ${st.min_turns}` : ""}
            </span>
          </Toolbar>
        </Card>
      )}
      {s.status === "assessing" && <BusyPill>Assessing the debate…</BusyPill>}
      {s.status === "assessed" && s.assessment && <AssessmentCard a={s.assessment} points={s.points_awarded} onAgain={onAgain} />}
    </div>
  );
}

function Dots({ n }: { n: number }) {
  return (
    <span className="dots" aria-label={`${n} of 5`}>
      {[1, 2, 3, 4, 5].map((i) => (
        <i key={i} className={i <= n ? "on" : undefined} />
      ))}
    </span>
  );
}

function AssessmentCard({ a, points, onAgain }: { a: Assessment; points: number; onAgain: () => void }) {
  return (
    <Card data-testid="op-assessment">
      <CardHeader title="Assessment" badges={<Pill tone="acc">{a.total} / 25</Pill>} />
      <p className="text-[14.5px]">{a.verdict}</p>
      <div className="rubric">
        {RUBRIC.map(({ key, label }) => (
          <div key={key} className="contents" data-testid="rubric-row">
            <span className="font-medium">{label}</span>
            <Dots n={a[key].score} />
            <span className="rubric-why text-muted">{a[key].why}</span>
          </div>
        ))}
      </div>
      {a.misconceptions.length > 0 && (
        <Callout tone="warn" title="Worth another look">
          <ul className="list-disc pl-5">
            {a.misconceptions.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </Callout>
      )}
      <Toolbar>
        <span className="text-[13px] text-muted">{points > 0 ? `+${points} points.` : "Points are given once per path."} The sourced list is below.</span>
        <Button size="sm" variant="ghost" onClick={onAgain} data-testid="op-again">
          Debate again
        </Button>
      </Toolbar>
    </Card>
  );
}

function Reveal({ st, missed }: { st: Stage; missed: number[] }) {
  return (
    <section className="flex flex-col gap-3" aria-labelledby="op-list-h" data-testid="op-reveal">
      <h2 id="op-list-h">What the papers say is open</h2>
      {st.problems.map((p) => (
        <ProblemCard key={p.id} p={p} pathId={st.path_id} missed={missed.includes(p.n)} />
      ))}
    </section>
  );
}

function ProblemCard({ p, pathId, missed }: { p: OpenProblem; pathId: string; missed: boolean }) {
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const qc = useQueryClient();
  const extend = useMutation({
    mutationFn: () => openProblems.extend(pathId, "open_problem", p.id),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["paths"] });
      toast("Building a path for this problem");
      void navigate({ to: "/paths/$pathId", params: { pathId: r.id } });
    },
  });
  // M8: keep the problem as a question, to build toward later from the Research board
  const toBank = useMutation({
    mutationFn: () => bank.fromOpenProblem(p.id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["open-problems", pathId] });
      void qc.invalidateQueries({ queryKey: ["bank"] });
      toast("Added to Research");
    },
  });
  const inBank = p.bank_item_id || toBank.isSuccess;
  return (
    <Card data-testid="op-problem">
      <div className="flex flex-wrap items-start gap-2">
        <span className="tabular-nums text-muted">{p.n}.</span>
        <p className="min-w-0 flex-1 text-[14.5px] font-medium">{p.statement}</p>
        {missed && <Pill tone="warn">you didn't raise this</Pill>}
      </div>
      <p className="text-[13.5px] text-muted">
        <strong className="font-medium text-fg">Why it's hard: </strong>
        {p.why_hard}
      </p>
      <dl className="kv">
        <dt>Named in</dt>
        <dd>
          {p.sources.map((x, i) => (
            <span key={x.paper_id}>
              {i > 0 && "; "}
              {x.title}
              {x.year ? ` (${x.year})` : ""} <span className="text-muted">· {x.read_from}</span>
            </span>
          ))}
        </dd>
        {p.attacked_by.length > 0 && (
          <>
            <dt>Attacked by</dt>
            <dd>{p.attacked_by.map((x) => `${x.title}${x.year ? ` (${x.year})` : ""}`).join("; ")}</dd>
          </>
        )}
      </dl>
      <Toolbar>
        {p.child_path_id ? (
          <Link to="/paths/$pathId" params={{ pathId: p.child_path_id }} className="text-[13px] text-accent hover:underline" data-testid="op-child">
            Open its path →
          </Link>
        ) : (
          <Button size="sm" onClick={() => extend.mutate()} disabled={extend.isPending} data-testid="op-extend">
            {extend.isPending ? "Starting…" : "Build a path for this problem"}
          </Button>
        )}
        {inBank ? (
          <span className="text-[13px] text-muted" data-testid="op-in-bank">
            In{" "}
            <Link to="/research" search={p.bank_item_id ? { item: p.bank_item_id } : {}} className="text-accent hover:underline">
              Research
            </Link>
          </span>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => toBank.mutate()} disabled={toBank.isPending} data-testid="op-to-bank">
            Add to Research
          </Button>
        )}
      </Toolbar>
      <ErrorText error={extend.error ?? toBank.error} />
    </Card>
  );
}
