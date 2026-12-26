/** The five passes of a primary paper (docs/phases/M7.md §7.2–7.3), shared by the reader's Passes tab and the
 * wide view: answer boxes that save themselves, selection → question bank, Discuss / Mark done, pass 2's
 * dimensions. One implementation; the two places differ only in layout. */
import { useIsMutating, useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { answerMutationKey, answerSavesLanded, bank, dimKey, passes, passOf, type Dimension, type ItemKind, type PaperPasses, type PassSpec } from "../../lib/passes";
import { startAsk } from "../../routes/reader/ask";
import { useReader, type ThreadRun } from "../../routes/reader/store";
import { useToast } from "../toast";
import { ScoreBadge, useScoreAgain } from "./Scorecard";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";
import { Pill } from "../ui/pill";
import { Popover, type Anchor } from "../ui/popover";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { firstOpenPass, isPassLocked } from "./passOrder";

const DOT_WORD = { done: "done", started: "started", open: "open" } as const;

/** Bring an answer box into view and flash it (no animation under reduced motion); `focus` only where the
 * keyboard won't jump up (not on a phone). Shared by the wide view's answer chips and the reader's Edit answer
 * (M14 §14.1.8, M14b §14.6). False when the box isn't on screen. */
export function showAnswerBox(paperId: number, key: string, focus: boolean): boolean {
  const el = document.getElementById(`ans-${paperId}-${key}`);
  if (!el) return false;
  el.scrollIntoView({ block: "center" });
  el.classList.remove("answer-flash");
  void el.offsetWidth; // restart the flash if it's still running
  el.classList.add("answer-flash");
  setTimeout(() => el.classList.remove("answer-flash"), 1600);
  if (focus) el.focus({ preventScroll: true });
  return true;
}

/** One answer: saves on pause and on blur; selecting text in it offers → Question / → Experiment idea. */
export function AnswerBox({
  data,
  k,
  label,
  help,
  rows = 3,
  placeholder,
  hideLabel,
}: {
  data: PaperPasses;
  k: string;
  label: string;
  /** The question is shown beside the box already (wide dimensions): keep the label for screen readers only. */
  hideLabel?: boolean;
  help?: string;
  rows?: number;
  placeholder?: string;
}) {
  const qc = useQueryClient();
  const saved = data.answers[k] ?? "";
  const [text, setText] = useState(saved);
  const last = useRef(saved);
  const save = useMutation({
    mutationKey: answerMutationKey(data.paper_id),
    mutationFn: (v: string) => passes.answer(data.paper_id, k, v, data.path?.id),
    onSuccess: (r, v) => {
      last.current = v;
      // keep the cached answers, dots and the pass's score (stale as you type, M14) current without refetching
      // over what's being typed; a pass 2 score belongs to this path only, so other paths' caches keep theirs
      const n = String(passOf(k));
      qc.setQueriesData<PaperPasses>({ queryKey: ["passes", data.paper_id] }, (old) =>
        old
          ? {
              ...old,
              strip: r.strip,
              answers: v.trim() ? { ...old.answers, [k]: v } : Object.fromEntries(Object.entries(old.answers).filter(([x]) => x !== k)),
              scores: r.score && (n !== "2" || old.path?.id === data.path?.id) ? { ...old.scores, [n]: r.score } : old.scores,
            }
          : old,
      );
      void qc.invalidateQueries({ queryKey: ["thread"] }); // a review's answer chips show the current answer
      if (data.path) void qc.invalidateQueries({ queryKey: ["path", data.path.id] });
    },
  });
  useEffect(() => {
    if (text === last.current) return;
    const t = setTimeout(() => save.mutate(text), 900);
    return () => clearTimeout(t);
  }, [text]);
  const [sel, setSel] = useState<{ text: string; anchor: Anchor } | null>(null);
  const id = `ans-${data.paper_id}-${k}`;
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "text-[13px] font-medium"}>
        {label}
      </label>
      {help && <span className="-mt-0.5 text-xs text-muted">{help}</span>}
      <textarea
        id={id}
        rows={rows}
        value={text}
        placeholder={placeholder ?? "Your answer"}
        data-answer={k}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => text !== last.current && save.mutate(text)}
        onMouseUp={(e) => {
          const ta = e.currentTarget;
          const s = ta.value.slice(ta.selectionStart, ta.selectionEnd).trim();
          if (!s) return setSel(null);
          const r = ta.getBoundingClientRect();
          setSel({ text: s, anchor: { left: e.clientX - 80, right: e.clientX + 80, top: r.top, bottom: r.top } });
        }}
      />
      {save.isPending && <span className="text-[11.5px] text-muted">Saving…</span>}
      <ErrorText error={save.error} />
      {sel && <ToBank data={data} k={k} text={sel.text} anchor={sel.anchor} onClose={() => setSel(null)} />}
    </div>
  );
}

function ToBank({ data, k, text, anchor, onClose }: { data: PaperPasses; k: string; text: string; anchor: Anchor; onClose: () => void }) {
  const toast = useToast((s) => s.show);
  const qc = useQueryClient();
  const add = useMutation({
    mutationFn: (kind: ItemKind) =>
      bank.create({ kind, text, path_id: data.path?.id ?? null, source_paper_id: data.paper_id, source_key: k, source_quote: text, paper_ids: [data.paper_id] }),
    onSuccess: (_r, kind) => {
      toast(`Added to Research as ${kind === "experiment" ? "an experiment idea" : "a question"}`);
      void qc.invalidateQueries({ queryKey: ["bank"] });
      onClose();
    },
  });
  return (
    <Popover anchor={anchor} onClose={onClose} label="Send to Research" width={290} autoFocus={false}>
      <div className="flex flex-wrap gap-1.5" data-testid="to-bank">
        <Button size="sm" onClick={() => add.mutate("question")} disabled={add.isPending}>
          → Question
        </Button>
        <Button size="sm" onClick={() => add.mutate("experiment")} disabled={add.isPending}>
          → Experiment idea
        </Button>
      </div>
      <ErrorText error={add.error} />
    </Popover>
  );
}

/** Where a pass review opens: the reader's Passes tab (default), or the host's own place (the wide view, §7.9). */
export type OpenReview = (threadId: string, runId: string, pass: number) => void;

/** A pass review in the reader: its Passes tab shows the thread (with the run answering in it, if any); from
 * anywhere else, go to the reader first. Discuss's default and the wide view's "Open in the reader" (§7.9). */
export function useOpenPassThreadInReader() {
  const navigate = useNavigate();
  return (paperId: number, threadId: string, run?: ThreadRun) => {
    useReader.getState().openPassThread(threadId, run, paperId);
    if (location.pathname !== `/read/${paperId}`) void navigate({ to: "/read/$paperId", params: { paperId: String(paperId) } });
  };
}

/** Discuss this pass: a new review thread, shown in the reader's Passes tab unless `onOpen` takes it. `onOpen`
 * belongs to the wide view: if the learner has left that page before the thread exists, the reader shows it. */
export function useDiscuss(data: PaperPasses, onOpen?: OpenReview) {
  const qc = useQueryClient();
  const inReader = useOpenPassThreadInReader();
  return useMutation({
    mutationFn: async (passNo: number) => {
      await answerSavesLanded(qc, data.paper_id);
      return startAsk({ paper_id: data.paper_id, mode: "thread", pass_review: passNo, path_id: data.path?.id });
    },
    onSuccess: (r, passNo) => {
      void qc.invalidateQueries({ queryKey: ["threads", data.paper_id] });
      useReader.getState().leaveAnswer(false); // a new review: an Edit answer's way back to an older one goes
      if (!r.thread_id) return;
      if (onOpen && location.pathname === `/read/${data.paper_id}/passes`) return onOpen(r.thread_id, r.run_id, passNo);
      inReader(data.paper_id, r.thread_id, { runId: r.run_id });
    },
  });
}

export function useDone(data: PaperPasses) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  return useMutation({
    mutationFn: ({ n, done }: { n: number; done: boolean }) => passes.done(data.paper_id, n, done),
    onSuccess: (_r, { n, done }) => {
      void qc.invalidateQueries({ queryKey: ["passes", data.paper_id] });
      if (data.path) void qc.invalidateQueries({ queryKey: ["path", data.path.id] });
      toast(done ? `Pass ${n} done` : `Pass ${n} reopened`);
    },
  });
}

/** Discuss / Mark done for one pass. `onShowReview`: this pass's review is already open beside it (the wide
 * view), so the button goes to it instead of starting a second one. */
export function PassActions({
  data,
  n,
  discussLabel = "Discuss this pass",
  onDiscuss,
  onShowReview,
}: {
  data: PaperPasses;
  n: number;
  discussLabel?: string;
  onDiscuss?: OpenReview;
  onShowReview?: () => void;
}) {
  const discuss = useDiscuss(data, onDiscuss);
  const done = useDone(data);
  const again = useScoreAgain(data.paper_id, n, data.path?.id ?? null);
  const toast = useToast((s) => s.show);
  const isDone = data.done.includes(n);
  const score = data.scores?.[String(n)];
  const canAgain = !!score && score.status !== "running" && (score.stale || score.status === "failed") && data.grader?.ok;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap items-center gap-1.5">
        {onShowReview ? (
          <Button size="sm" variant="ghost" onClick={onShowReview} data-testid={`discuss-${n}`} data-review-open>
            Review open
          </Button>
        ) : (
          <Button size="sm" onClick={() => discuss.mutate(n)} disabled={discuss.isPending} data-testid={`discuss-${n}`}>
            {discussLabel}
          </Button>
        )}
        {score && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => again.mutate(undefined, { onSuccess: () => toast(`Scoring pass ${n}: the score shows in its review`) })}
            disabled={!canAgain || again.isPending}
            title={!data.grader?.ok ? (data.grader?.reason ?? undefined) : canAgain ? undefined : score.status === "running" ? "Scoring…" : "Answers haven't changed since this score"}
            data-testid={`score-again-${n}`}
          >
            Score again
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => done.mutate({ n, done: !isDone })} disabled={done.isPending} data-testid={`done-${n}`}>
          {isDone ? "Reopen" : "Mark done"}
        </Button>
      </div>
      <ErrorText error={discuss.error ?? done.error ?? again.error} />
    </div>
  );
}

/** Pass 2's questions: one per dimension of the path. */
export function DimensionAnswers({ data }: { data: PaperPasses }) {
  if (!data.path) return <span className="text-xs text-muted">Pass 2 uses a path's dimensions. Mark this paper primary on a path to get them.</span>;
  return (
    <>
      <DimsStatusNote data={data} />
      {data.dimensions.map((d) => (
        <AnswerBox key={d.id} data={data} k={dimKey(d.id)} label={d.name} help={d.question} rows={2} />
      ))}
    </>
  );
}

export function DimsStatusNote({ data }: { data: PaperPasses }) {
  const st = data.path?.dims_status;
  if (st === "proposing") return <Pill>Proposing dimensions for this path…</Pill>;
  if (st === "no_model") return <span className="text-xs text-warn">No AI model is set up to propose dimensions ({data.path?.dims_error}). Add your own in the wide view.</span>;
  if (st === "failed") return <span className="text-xs text-warn">Proposing dimensions failed: {data.path?.dims_error}</span>;
  return null;
}

/** The accordion of passes in the reader's panel. Pass 2 and the critique open in the wide view too.
 * `inOrder` (a primary paper, M10a): a pass opens once the one before it is done (passOrder.ts). */
export function PassAccordion({ data, onWide, inOrder = false }: { data: PaperPasses; onWide: (pass: number) => void; inOrder?: boolean }) {
  const firstOpen = firstOpenPass(data.strip);
  // the next pass opens as the one before it is marked done
  useEffect(() => {
    if (firstOpen !== null) setOpen((s) => (s.has(firstOpen) ? s : new Set(s).add(firstOpen)));
  }, [firstOpen]);
  const [openSet, setOpen] = useState<Set<number>>(() => new Set([firstOpenPass(data.strip) ?? 1]));
  // the reader's Edit answer (M14b): open that pass, then bring its box into view, flashed (once per request)
  const focus = useReader((s) => s.focusAnswer);
  useEffect(() => {
    if (!focus || handledFocus.has(focus.n)) return;
    const n = passOf(focus.key);
    setOpen((s) => (s.has(n) ? s : new Set(s).add(n)));
    const t = setTimeout(() => {
      handledFocus.add(focus.n);
      showAnswerBox(data.paper_id, focus.key, !window.matchMedia("(max-width: 760px)").matches);
    }, 60);
    return () => clearTimeout(t);
  }, [focus?.n]);
  return (
    <div className="flex flex-col gap-2" data-testid="passes">
      {data.passes.map((ps, i) => {
        const n = i + 1;
        const st = data.strip[i];
        if (isPassLocked(data.strip, n, inOrder))
          return (
            <div key={ps.key} className="pass-box opacity-60" data-testid={`pass-locked-${n}`}>
              <div className="flex items-center gap-2 px-2.5 py-[9px] text-[13.5px] font-semibold">
                <span className="pnum">{n}</span>
                <span className="min-w-0 flex-1">{ps.title}</span>
                <Pill>After pass {n - 1}</Pill>
              </div>
            </div>
          );
        return (
          <details
            key={ps.key}
            className="pass-box"
            open={openSet.has(n)}
            onToggle={(e) => {
              const isOpen = (e.currentTarget as HTMLDetailsElement).open;
              setOpen((s) => {
                const x = new Set(s);
                if (isOpen) x.add(n);
                else x.delete(n);
                return x;
              });
            }}
          >
            <summary>
              <span className="pnum" data-done={st === "done"}>
                {st === "done" ? "✓" : n}
              </span>
              <span className="min-w-0 flex-1">{ps.title}</span>
              <ScoreBadge s={data.scores?.[String(n)]} n={n} />
              <Pill tone={st === "done" ? "good" : st === "started" ? "acc" : "neutral"}>{DOT_WORD[st]}</Pill>
            </summary>
            <div className="pass-in">
              <span className="text-xs text-muted">{ps.hint}</span>
              <PassBody data={data} ps={ps} />
              {ps.dimensions && (
                <Button size="sm" variant="ghost" className="self-start" onClick={() => onWide(n)}>
                  Edit dimensions in the wide view →
                </Button>
              )}
              {ps.key === "p5" && (
                <Button size="sm" variant="ghost" className="self-start" onClick={() => onWide(n)}>
                  Write the critique in the wide view →
                </Button>
              )}
              {ps.key === "p4" && <StartFromPass4 data={data} />}
              <PassActions data={data} n={n} />
            </div>
          </details>
        );
      })}
    </div>
  );
}

/** Edit answer requests already shown (a remount of the accordion doesn't flash the box again). */
const handledFocus = new Set<number>();

/** Pass 4's "Start an experiment": the journal's own Start drawer (M9a), prefilled from the pass 4 answers
 * (title from the mechanism, hypothesis from the smallest experiment) with this paper attached. */
export function StartFromPass4({ data }: { data: PaperPasses }) {
  const [open, setOpen] = useState(false);
  // an answer still saving would be missing from the prefill (the drawer reads it once): wait for it
  const saving = useIsMutating({ mutationKey: answerMutationKey(data.paper_id) }) > 0;
  const mech = (data.answers["p4.mechanism"] ?? "").trim();
  const plan = (data.answers["p4.plan"] ?? "").trim();
  const firstLine = (t: string) => t.split(/\n/)[0].replace(/\s+/g, " ").slice(0, 120).replace(/[.?!…]$/, "");
  return (
    <>
      <Button size="sm" variant="ghost" className="self-start" onClick={() => setOpen(true)} disabled={saving} title={saving ? "Saving your answers…" : undefined} data-testid="pass4-experiment">
        Start an experiment
      </Button>
      <StartExperimentDrawer
        open={open}
        onClose={() => setOpen(false)}
        prefill={{
          title: (mech ? `Implement: ${firstLine(mech)}` : `Implement one mechanism of ${firstLine(data.title)}`).slice(0, 200),
          hypothesis: (plan || mech).slice(0, 4000),
          papers: [{ id: data.paper_id, title: data.title, year: null }],
          from: "Pass 4",
        }}
      />
    </>
  );
}

/** A pass's questions (pass 2: the path's dimensions). */
export function PassBody({ data, ps }: { data: PaperPasses; ps: PassSpec }) {
  if (ps.dimensions) return <DimensionAnswers data={data} />;
  return (
    <>
      {(ps.questions ?? []).map((q) => (
        <AnswerBox key={q.key} data={data} k={`${ps.key}.${q.key}`} label={q.text} rows={ps.key === "p5" ? 3 : 2} />
      ))}
    </>
  );
}

/** Editing a path's dimensions (wide view): suggestions to keep or skip, the learner's own, add, remove.
 * `answers={false}`: pass 2 is still locked (pass 1 not done), so only the path's dimensions are edited. */
export function DimensionsEditor({ data, answers = true }: { data: PaperPasses; answers?: boolean }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const pathId = data.path?.id ?? "";
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["passes", data.paper_id] });
    void qc.invalidateQueries({ queryKey: ["comparison", pathId] });
  };
  const keep = useMutation({ mutationFn: (id: string) => passes.keepDimension(pathId, id), onSuccess: refresh });
  const skip = useMutation({ mutationFn: (id: string) => passes.removeDimension(pathId, id), onSuccess: refresh });
  const remove = useMutation({
    mutationFn: (id: string) => passes.removeDimension(pathId, id),
    onSuccess: () => (refresh(), toast("Dimension removed. Your answers are kept")),
  });
  const propose = useMutation({ mutationFn: () => passes.propose(pathId), onSuccess: () => (refresh(), toast("Proposing more dimensions…")) });
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Dimension | null>(null);
  if (!data.path) return null;
  return (
    <div className="flex flex-col gap-2" data-testid="dims-editor">
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" onClick={() => propose.mutate()} disabled={propose.isPending || data.path.dims_status === "proposing"}>
          Propose more
        </Button>
        <Button size="sm" onClick={() => (setEditing(null), setAdding(true))}>
          Add
        </Button>
        <DimsStatusNote data={data} />
      </div>
      <p className="m-0 text-[13px] text-muted">Proposed for this path from its topic and papers; change them freely. Removing one keeps your answers.</p>
      {(adding || editing) && <DimForm pathId={pathId} dim={editing} onDone={() => (setAdding(false), setEditing(null), refresh())} />}
      {data.suggestions.map((d) => (
        <div key={d.id} className="dim-row sugg" data-testid="dim-suggestion">
          <div>
            <div className="font-semibold">{d.name}</div>
            <div className="text-xs text-muted">{d.question}</div>
          </div>
          <span className="text-xs text-muted">Suggested. Your own dimensions are never replaced.</span>
          <div className="flex gap-1.5">
            <Button size="sm" onClick={() => keep.mutate(d.id)} disabled={keep.isPending}>
              Keep
            </Button>
            <Button size="sm" variant="ghost" onClick={() => skip.mutate(d.id)} disabled={skip.isPending}>
              Skip
            </Button>
          </div>
        </div>
      ))}
      {data.dimensions.map((d) => (
        <div key={d.id} className="dim-row" data-testid="dim-row">
          <div>
            <div className="font-semibold">
              {d.name} {d.source === "learner" && <Pill>yours</Pill>}
            </div>
            <div className="text-xs text-muted">{d.question}</div>
          </div>
          {answers ? <AnswerBox data={data} k={dimKey(d.id)} label={d.name} rows={2} hideLabel /> : <span />}
          <div className="flex gap-1">
            <Button size="sm" variant="ghost" onClick={() => (setAdding(false), setEditing(d))}>
              Edit
            </Button>
            <Button size="sm" variant="ghost" onClick={() => remove.mutate(d.id)} disabled={remove.isPending} title="Remove this dimension (answers are kept)">
              Remove
            </Button>
          </div>
        </div>
      ))}
      <ErrorText error={keep.error ?? skip.error ?? remove.error ?? propose.error} />
    </div>
  );
}

function DimForm({ pathId, dim, onDone }: { pathId: string; dim: Dimension | null; onDone: () => void }) {
  const [name, setName] = useState(dim?.name ?? "");
  const [question, setQuestion] = useState(dim?.question ?? "");
  const save = useMutation({
    mutationFn: (): Promise<unknown> => (dim ? passes.updateDimension(pathId, dim.id, name.trim(), question.trim()) : passes.addDimension(pathId, name.trim(), question.trim())),
    onSuccess: onDone,
  });
  return (
    <form
      className="flex flex-col gap-2 rounded-[var(--radius-control)] border border-line p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim() && question.trim()) save.mutate();
      }}
    >
      <label className="flex flex-col gap-1 text-[13px] font-medium">
        Name
        <input value={name} maxLength={60} onChange={(e) => setName(e.target.value)} placeholder="e.g. Action space" autoFocus />
      </label>
      <label className="flex flex-col gap-1 text-[13px] font-medium">
        Question
        <input value={question} maxLength={300} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. How are actions represented and generated?" />
      </label>
      <div className="flex gap-1.5">
        <Button size="sm" variant="primary" type="submit" disabled={save.isPending || !name.trim() || !question.trim()}>
          {dim ? "Save" : "Add dimension"}
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
      <ErrorText error={save.error} />
    </form>
  );
}
