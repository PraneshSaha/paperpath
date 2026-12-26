import { Link, useNavigate } from "@tanstack/react-router";
import { DiscussionList } from "../../components/discussion/DiscussionList";
import { useDiscussions } from "../../lib/discussions";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, MessagesSquare, Pencil, Square, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { AnswerChip, replyKey, type AnswerRefs } from "../../components/ai/answerchip";
import { Composer } from "../../components/ai/composer";
import { Markdown, preloadMarkdown, StreamingText } from "../../components/ai/markdown";
import { RefChip } from "../../components/ai/refchip";
import { useConceptCard } from "../../components/path/ConceptDrawer";
import { Scorecard, type Disagree } from "../../components/path/Scorecard";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { ErrorText } from "../../components/ui/field";
import { Popover, type Anchor } from "../../components/ui/popover";
import { Toolbar } from "../../components/ui/toolbar";
import { aboutItem, aboutRef, knownRef, type AnswerRef, type ReviewItem } from "../../lib/answerRefs";
import { lib } from "../../lib/library";
import { qa, useRun, watchRuns, type Availability, type AskBody, type Ref, type Thread, type Turn } from "../../lib/qa";
import { SetupAI } from "./cards";
import { useReader, type ThreadRun } from "./store";

/** Can Explain/Ask run, with which model, and can it read images? */
export function useAvailability() {
  const q = useQuery({ queryKey: ["qa-availability"], queryFn: qa.availability, staleTime: 30_000 });
  useEffect(() => {
    if (q.data?.ok) preloadMarkdown(); // idle-load the answer renderer once asking is possible
  }, [q.data?.ok]);
  return q;
}

/** Why Explain/Ask are disabled right now (undefined = they're available). */
export function blockReason(av: Availability | undefined): string | undefined {
  if (!av) return "Checking the AI provider…";
  return av.ok ? undefined : "Set up an AI provider in Preferences → AI providers to ask questions";
}

/** Start a run, making sure its events are captured from the first one. */
export async function startAsk(body: AskBody) {
  watchRuns();
  return qa.ask(body);
}

function ModelLine({ model, provider }: { model?: string | null; provider?: string | null }) {
  if (!model) return null;
  return <span className="text-[11.5px] text-muted">Answered by {provider && provider !== model ? `${provider} · ${model}` : model}</span>;
}

/** The quick answer for a selection: streams in a popover; Continue in thread keeps it. */
export function ExplainPopover({ anchor, runId, onClose, onJumpPage }: { anchor: Anchor; runId: string; onClose: () => void; onJumpPage: (page0: number) => void }) {
  const run = useRun(runId);
  const qc = useQueryClient();
  const openThread = useReader((s) => s.openThread);
  const streaming = run?.status === "streaming";
  const toThread = useMutation({
    mutationFn: () => qa.toThread(runId),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["threads"] });
      void qc.invalidateQueries({ queryKey: ["annotations"] });
      openThread(r.thread_id);
      onClose();
    },
  });
  const kept = run?.threadId;
  useEffect(() => {
    if (!kept) return;
    void qc.invalidateQueries({ queryKey: ["threads"] });
    void qc.invalidateQueries({ queryKey: ["annotations"] });
  }, [kept, qc]);
  const close = () => {
    if (streaming) void qa.cancel(runId).catch(() => undefined); // don't keep a model busy for a closed popover
    onClose();
  };
  return (
    <Popover anchor={anchor} onClose={close} label="Explanation" width={400} autoFocus={false} className="gap-2 p-3" grow={Math.round(window.innerHeight * 0.5)}>
      {/* the answer scrolls inside the room on the side it opened (Popover `grow`); chips and buttons stay put */}
      <div className="max-h-[min(50vh,calc(var(--pop-room,100vh)-130px))] overflow-y-auto pr-1" data-testid="explain-answer">
        <StreamingText text={run?.text ?? ""} streaming={streaming} />
      </div>
      {run?.refs && run.refs.length > 0 && <Refs refs={run.refs} onJumpPage={onJumpPage} />}
      {run?.status === "error" && <ErrorText error={new Error(run.error)} />}
      {run?.status === "cancelled" && <span className="text-xs text-muted">Stopped.</span>}
      <Toolbar>
        {streaming ? (
          <Button size="sm" onClick={() => void qa.cancel(runId)}>
            <Square size={12} strokeWidth={2.4} /> Stop
          </Button>
        ) : (
          run?.status === "done" && (
            <Button size="sm" variant="primary" onClick={() => toThread.mutate()} disabled={toThread.isPending}>
              <MessagesSquare size={14} strokeWidth={1.7} /> Continue in thread
            </Button>
          )
        )}
        {kept && <span className="text-xs text-muted">Saved: the “explained” link by the passage reopens it</span>}
        <span className="flex-1" />
        <ModelLine model={run?.model} />
      </Toolbar>
      <ErrorText error={toThread.error} />
    </Popover>
  );
}

/** "Read this" chips: sections scroll the reader, papers open or get added, concepts wait for M3. */
export function Refs({ refs, onJumpPage }: { refs: Ref[]; onJumpPage: (page0: number) => void }) {
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const openConcept = useConceptCard((s) => s.open);
  const qc = useQueryClient();
  const add = useMutation({
    mutationFn: (r: Ref) => lib.fetch(r.arxiv_id ? { arxiv_id: r.arxiv_id } : { paper_id: r.paper_id }),
    onSuccess: (res) => {
      toast(res.already ? "Already in your library" : "Added: downloading the PDF");
      void qc.invalidateQueries({ queryKey: ["library"] });
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't add that paper"),
  });
  return (
    <div className="flex flex-wrap gap-1.5" aria-label="Suggested reading">
      {refs.map((r, i) => {
        if (r.kind === "section")
          return (
            <RefChip key={i} kind="section" sub={r.page != null ? `p. ${r.page + 1}` : undefined} title={r.reason || "Go to this section"} onClick={() => r.page != null && onJumpPage(r.page)}>
              §&nbsp;{r.label}
            </RefChip>
          );
        if (r.kind === "paper") {
          const sub = r.year ? String(r.year) : undefined;
          if (r.in_library && r.paper_id)
            return (
              <RefChip
                key={i}
                kind="paper"
                sub={r.page != null ? `p. ${r.page + 1}` : sub}
                title={r.reason || "Open this paper"}
                onClick={() => void navigate({ to: "/read/$paperId", params: { paperId: String(r.paper_id) }, search: r.page != null ? { page: r.page + 1 } : {} })}
              >
                {r.label}
              </RefChip>
            );
          if (r.arxiv_id || r.paper_id)
            return (
              <RefChip key={i} kind="paper" sub={add.isPending ? "adding…" : "Add"} title={`${r.reason ? r.reason + " · " : ""}Add it to your library`} onClick={() => !add.isPending && add.mutate(r)}>
                {r.label}
              </RefChip>
            );
          return (
            <RefChip key={i} kind="paper" sub={sub} title={r.reason || "Not found online yet"}>
              {r.label}
            </RefChip>
          );
        }
        return (
          <RefChip key={i} kind="concept" title={r.reason || "Open the concept card"} onClick={() => openConcept(r.concept_id ? { id: r.concept_id } : { name: r.label })}>
            {r.label}
          </RefChip>
        );
      })}
    </div>
  );
}

/** The reader's Edit answer for one of a pass review's answers (M14b §14.6): the action, or null when that box
 * won't exist in the reader's Passes tab (a removed question, a locked pass, or pass 2 of another path). */
export type AnswerEdit = (item: ReviewItem, thread: Thread) => (() => void) | null;

// ---- Threads tab ---------------------------------------------------------------------------------
export function ThreadsTab({ paperId, onJumpPage, answerEdit }: { paperId: number; onJumpPage: (page0: number) => void; answerEdit?: AnswerEdit }) {
  const thread = useReader((s) => s.thread);
  const openThread = useReader((s) => s.openThread);
  if (thread) return <ThreadView key={thread} id={thread} paperId={paperId} onBack={() => openThread(null)} onJumpPage={onJumpPage} answerEdit={answerEdit} />;
  return <ThreadList paperId={paperId} />;
}

function ThreadList({ paperId }: { paperId: number }) {
  const threads = useQuery({ queryKey: ["threads", paperId], queryFn: () => qa.threads(paperId) });
  const av = useAvailability();
  const reason = blockReason(av.data);
  const openThread = useReader((s) => s.openThread);
  const qc = useQueryClient();
  const start = useMutation({
    mutationFn: (question: string) => startAsk({ paper_id: paperId, mode: "thread", question }),
    onSuccess: (r, question) => {
      if (r.thread_id) openThread(r.thread_id, { runId: r.run_id, question });
      void qc.invalidateQueries({ queryKey: ["threads", paperId] });
    },
  });
  const list = threads.data ?? [];
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {list.length === 0 ? (
        <Callout>
          Select a passage and choose <b>Ask in thread</b>, or ask about the whole paper below. Threads are saved with the paper.
        </Callout>
      ) : (
        <ul className="flex flex-col gap-1.5" aria-label="Threads">
          {list.map((t) => (
            <li key={t.id}>
              <button type="button" onClick={() => openThread(t.id)} className="flex w-full flex-col gap-0.5 rounded-md border border-line p-2 text-left hover:bg-surface-2">
                <span className="line-clamp-2 text-[13px]">{t.title}</span>
                <span className="flex gap-2 text-[11.5px] text-muted">
                  {t.page != null && <span>p. {t.page + 1}</span>}
                  <span>
                    {t.answers} answer{t.answers === 1 ? "" : "s"}
                  </span>
                  <span className="ml-auto">{new Date(t.updated_at).toLocaleDateString()}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <PaperDiscussions paperId={paperId} />
      <div className="mt-auto flex flex-col gap-1">
        {av.data && !av.data.ok && <SetupAI />}
        <Composer placeholder="Ask about this paper…" onSend={(q) => start.mutate(q)} running={start.isPending} disabled={Boolean(reason)} disabledReason={reason} />
        <ErrorText error={start.error} />
      </div>
    </div>
  );
}

/** One thread: its turns, the answer streaming in, and the composer. Off the reader's panel (the wide passes
 * view) `onRun` says where a new run is tracked and `hideBack` drops "All threads" (the host closes it).
 * A pass review (M14) also shows its scorecard first, and its answer chips call `onAnswerRef` (the wide view
 * shows the answer box); without it, a chip opens the answer read-only here, with `answerEdit` (the reader).
 * A reply can be linked to one answer (M14b §14.6): "I disagree" on a point, or "Reply about this" on a chip;
 * the link sits above the composer ("Replying about"), is kept with the draft and sent as `about`. */
export function ThreadView({
  id,
  paperId,
  onBack,
  onJumpPage,
  onRun,
  onAnswerRef,
  answerEdit,
  hideBack = false,
}: {
  id: string;
  paperId: number;
  onBack: () => void;
  onJumpPage: (page0: number) => void;
  onRun?: (id: string, run: ThreadRun) => void;
  onAnswerRef?: (ref: AnswerRef, thread: Thread) => void;
  answerEdit?: AnswerEdit;
  hideBack?: boolean;
}) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["thread", id], queryFn: () => qa.thread(id) });
  const active = useReader((s) => s.threadRuns[id]);
  const openThread = useReader((s) => s.openThread);
  const endRun = useReader((s) => s.endRun);
  const runId = active?.runId ?? q.data?.running ?? null;
  const run = useRun(runId);
  const av = useAvailability();
  const reason = blockReason(av.data);
  const streaming = run?.status === "streaming";
  const end = useRef<HTMLDivElement>(null);

  // when the answer finishes, reload the saved thread (it now holds the question and the answer)
  useEffect(() => {
    if (runId && run?.status === "done") {
      void qc.invalidateQueries({ queryKey: ["thread", id] }).then(() => endRun(id));
      void qc.invalidateQueries({ queryKey: ["threads", paperId] });
    }
    // a stopped or failed answer isn't saved: keep it (and its notice) on screen until the next question
  }, [run?.status, runId, id, paperId, qc, endRun, run]);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" }); // block body: Chrome's scrollIntoView now returns a Promise
  }, [run?.text, q.data?.turns.length]);

  const send = useMutation({
    mutationFn: ({ question, about }: { question: string; about?: { key: string; n: string } }) =>
      startAsk({ paper_id: paperId, mode: "thread", thread_id: id, question, ...(about ? { about: about.key } : {}) }),
    onSuccess: (r, { question, about }) => {
      const run = { runId: r.run_id, question, about: about?.n };
      if (onRun) onRun(id, run);
      else if (useReader.getState().panel === "passes") useReader.getState().openPassThread(id, run);
      else openThread(id, run);
    },
  });
  const t = q.data;
  const [peek, setPeek] = useState<{ ref: AnswerRef; anchor: Anchor } | null>(null);
  // "Replying about" (M14b): kept with the draft; a question since removed is never linked (the link drops)
  const about = useReader((s) => s.drafts[id]?.about ?? null);
  const linked = t?.pass_no && about ? aboutItem(about, t.review_items ?? []) : null;
  useEffect(() => {
    if (t && about && !linked) useReader.getState().setAbout(id, null);
  }, [t, about, Boolean(linked)]);
  const [prefill, setPrefill] = useState<{ text: string; nonce: number }>();
  const toComposer = (text = "") => setPrefill((p) => ({ text, nonce: (p?.nonce ?? 0) + 1 }));
  const link = (key: string) => {
    if (t && aboutItem(key, t.review_items ?? [])) useReader.getState().setAbout(id, key);
  };
  const disagree: Disagree = (point, side, key) => {
    link(key);
    toComposer(`About “${point.text}” (${side}): I disagree — `);
  };
  const refs = useMemo<AnswerRefs | undefined>(
    () =>
      t?.pass_no
        ? {
            items: t.review_items ?? [],
            onOpen: (ref, anchor) => (onAnswerRef ? onAnswerRef(ref, t) : setPeek({ ref, anchor })),
            onReply: (key) => {
              link(key);
              toComposer();
            },
          }
        : undefined,
    [t, onAnswerRef],
  );
  const showPending = Boolean(active && run && (run.status === "streaming" || !t?.turns.some((x) => x.role === "assistant" && x.text === run.text)));
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <ThreadHeader thread={t} id={id} paperId={paperId} onBack={onBack} onJumpPage={onJumpPage} hideBack={hideBack} />
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto" aria-label="Conversation">
        {q.isPending && <span className="text-xs text-muted">Loading…</span>}
        <ErrorText error={q.error} />
        {t?.pass_no ? <Scorecard paperId={paperId} passNo={t.pass_no} pathId={t.path_id} startedFrom={t.pass_score_id} onDisagree={disagree} /> : null}
        {t?.turns.map((turn, i) => <TurnView key={i} turn={turn} onJumpPage={onJumpPage} answerRefs={refs} />)}
        {showPending && active && (
          <>
            {(active.question || active.quote) && (
              <TurnView turn={{ role: "user", text: active.question ?? "", quote: active.quote ?? null, image: false, about: active.about ?? null }} onJumpPage={onJumpPage} answerRefs={refs} />
            )}
            <div className="flex flex-col gap-1.5" data-testid="thread-streaming">
              <StreamingText text={run?.text ?? ""} streaming={streaming} answerRefs={refs} />
              {run && run.refs.length > 0 && <Refs refs={run.refs} onJumpPage={onJumpPage} />}
              {run?.status === "error" && <ErrorText error={new Error(run.error)} />}
              {run?.status === "cancelled" && <span className="text-xs text-muted">Stopped. This answer wasn't saved.</span>}
            </div>
          </>
        )}
        <div ref={end} />
      </div>
      <Composer
        onSend={(text) => {
          const a = linked && about ? { key: about, n: linked.n } : undefined;
          useReader.getState().setAbout(id, null);
          send.mutate({ question: text, about: a });
        }}
        onStop={() => runId && void qa.cancel(runId)}
        running={streaming || send.isPending}
        disabled={Boolean(reason)}
        disabledReason={reason}
        autoFocus
        initial={useReader.getState().drafts[id]?.text ?? ""}
        onDraft={(text) => useReader.getState().setDraft(id, text)}
        prefill={prefill}
        header={
          linked && refs ? (
            <span className="composer-about" data-testid="replying-about">
              <span className="shrink-0">Replying about:</span>
              <AnswerChip refTo={linked.ref} refs={refs} variant="static" />
              <Button
                size="sm"
                variant="ghost"
                aria-label="Don't link this reply to an answer"
                data-testid="replying-about-clear"
                onClick={() => {
                  useReader.getState().setAbout(id, null);
                  toComposer();
                }}
              >
                <X size={13} strokeWidth={1.7} />
              </Button>
            </span>
          ) : undefined
        }
      />
      <ErrorText error={send.error} />
      {peek && t && refs && (
        <AnswerPopover
          thread={t}
          refTo={peek.ref}
          anchor={peek.anchor}
          onClose={() => setPeek(null)}
          edit={answerEdit}
          onReply={(key) => {
            setPeek(null);
            refs.onReply?.(key);
          }}
        />
      )}
    </div>
  );
}

/** A reviewer's answer chip in the reader (M14 §14.1.8): the learner's current answer, read-only, the wide view
 * to edit it (landing on that box), and (M14b) Edit answer here when that box is in the Passes tab, and Reply
 * about this. */
function AnswerPopover({ thread, refTo, anchor, onClose, edit, onReply }: { thread: Thread; refTo: AnswerRef; anchor: Anchor; onClose: () => void; edit?: AnswerEdit; onReply: (key: string) => void }) {
  const items = refTo.kind === "answers" ? thread.review_items.filter((i) => refTo.ns.includes(i.n)) : [];
  const editIt = items[0] && edit ? edit(items[0], thread) : null;
  const reply = replyKey(refTo, thread.review_items);
  return (
    <Popover anchor={anchor} onClose={onClose} label={refTo.kind === "pass" ? "The whole pass" : "Your answer"} width={340}>
      <div className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto text-[13px]" data-testid="answer-popover">
        {items.map((it) => (
          <div key={it.n} className="flex flex-col gap-0.5">
            <span className="text-xs text-muted">Your answer to: {it.question}</span>
            <span className={it.answer ? "whitespace-pre-wrap" : "text-muted"}>{it.answer || (it.removed ? "This question is no longer in the pass." : "Not answered yet.")}</span>
          </div>
        ))}
        {refTo.kind === "pass" && <span className="text-muted">A point about the whole of Pass {thread.pass_no}.</span>}
      </div>
      <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <Link
          to="/read/$paperId/passes"
          params={{ paperId: String(thread.paper_id) }}
          search={{
            pass: thread.pass_no ?? undefined,
            ...(thread.path_id ? { path: thread.path_id } : {}),
            thread: thread.id,
            about: thread.pass_no ?? undefined,
            ...(items[0] && !items[0].removed ? { answer_n: items[0].n } : {}),
          }}
          className="text-[12.5px] text-accent hover:underline"
          data-testid="answer-open-wide"
        >
          Open in the wide view
        </Link>
        {editIt && (
          <button
            type="button"
            className="text-[12.5px] text-accent hover:underline"
            data-testid="answer-edit"
            onClick={() => {
              onClose();
              editIt();
            }}
          >
            Edit answer
          </button>
        )}
        {reply && (
          <button type="button" className="text-[12.5px] text-accent hover:underline" data-testid="answer-reply" onClick={() => onReply(reply)}>
            Reply about this
          </button>
        )}
      </span>
    </Popover>
  );
}

/** For a dialog hosting a thread (the wide view's drawer): Esc in the thread header's title box cancels the
 * rename only, not the whole dialog. */
export function keepEscInThreadHeader(e: KeyboardEvent): void {
  const t = e.target as HTMLElement | null;
  if (t?.closest?.("[data-thread-header]") && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) e.preventDefault();
}

function ThreadHeader({ thread, id, paperId, onBack, onJumpPage, hideBack }: { thread?: Thread; id: string; paperId: number; onBack: () => void; onJumpPage: (p: number) => void; hideBack: boolean }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState("");
  const [confirm, setConfirm] = useState(false);
  const rename = useMutation({
    mutationFn: (v: string) => qa.rename(id, v),
    onSuccess: () => {
      setEditing(false);
      void qc.invalidateQueries({ queryKey: ["thread", id] });
      void qc.invalidateQueries({ queryKey: ["threads", paperId] });
    },
  });
  const remove = useMutation({
    mutationFn: () => qa.remove(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["threads", paperId] });
      void qc.invalidateQueries({ queryKey: ["annotations", paperId] });
      onBack();
    },
  });
  return (
    <div className="flex flex-col gap-1.5 border-b border-line pb-2" data-thread-header>
      <div className="flex items-center gap-1">
        {!hideBack && (
          <Button size="sm" variant="ghost" aria-label="All threads" onClick={onBack}>
            <ArrowLeft size={15} strokeWidth={1.6} />
          </Button>
        )}
        {editing ? (
          <form
            className="flex min-w-0 flex-1 gap-1"
            onSubmit={(e) => {
              e.preventDefault();
              if (title.trim()) rename.mutate(title.trim());
            }}
          >
            <input aria-label="Thread title" value={title} autoFocus onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setEditing(false)} className="!h-[var(--h-control-sm)] min-w-0 flex-1 text-[13px]" />
            <Button size="sm" type="submit" disabled={rename.isPending}>
              Save
            </Button>
          </form>
        ) : (
          <>
            {/* hosted (the wide view): the host's header is the heading; the title is a plain line under it */}
            {hideBack ? (
              <span className="min-w-0 flex-1 truncate text-[12.5px] text-muted" title={thread?.title}>
                {thread?.title ?? "…"}
              </span>
            ) : (
              <h2 className="min-w-0 flex-1 truncate text-[13.5px] font-semibold" title={thread?.title}>
                {thread?.title ?? "…"}
              </h2>
            )}
            <Button
              size="sm"
              variant="ghost"
              aria-label="Rename thread"
              onClick={() => {
                setTitle(thread?.title ?? "");
                setEditing(true);
              }}
            >
              <Pencil size={13} strokeWidth={1.7} />
            </Button>
            {confirm ? (
              <>
                <Button size="sm" variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>
                  Delete
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>
                  Keep
                </Button>
              </>
            ) : (
              <Button size="sm" variant="ghost" aria-label="Delete thread" onClick={() => setConfirm(true)}>
                <Trash2 size={13} strokeWidth={1.7} />
              </Button>
            )}
          </>
        )}
      </div>
      {confirm && <span className="text-xs text-muted">Deletes this conversation and its pin on the page.</span>}
      {thread?.page != null && (
        <button type="button" className="self-start text-xs text-accent hover:underline" onClick={() => onJumpPage(thread.page!)}>
          Go to the passage (p. {thread.page + 1})
        </button>
      )}
      <ErrorText error={rename.error || remove.error} />
    </div>
  );
}

function TurnView({ turn, onJumpPage, answerRefs }: { turn: Turn; onJumpPage: (p: number) => void; answerRefs?: AnswerRefs }) {
  if (turn.role === "user")
    return (
      <div className="flex flex-col gap-1 self-end rounded-lg bg-accent-weak px-2.5 py-1.5 text-[13px]" style={{ maxWidth: "92%" }} data-role="user">
        {turn.quote && <span className="line-clamp-3 border-l-2 border-accent pl-1.5 font-paper text-[12.5px] text-muted">{turn.quote}</span>}
        {turn.image && <span className="text-[11.5px] text-muted">[the selected area]</span>}
        {turn.about && answerRefs && <LinkedAnswer about={turn.about} refs={answerRefs} />}
        {turn.text && <span className="whitespace-pre-wrap">{turn.text}</span>}
      </div>
    );
  return (
    <div className="flex flex-col gap-1.5" data-role="assistant">
      <Markdown answerRefs={answerRefs}>{turn.text}</Markdown>
      {turn.refs.length > 0 && <Refs refs={turn.refs} onJumpPage={onJumpPage} />}
      <ModelLine model={turn.model} provider={turn.provider} />
    </div>
  );
}

/** A reply linked to an answer (M14b): the same chip, as words, above the learner's text. */
function LinkedAnswer({ about, refs }: { about: string; refs: AnswerRefs }) {
  const ref = knownRef(aboutRef(about), refs.items);
  return ref ? <AnswerChip refTo={ref} refs={refs} variant="static" /> : null;
}

/** Discussions that include this paper (M10): listed under the Ask threads, when there are any. */
function PaperDiscussions({ paperId }: { paperId: number }) {
  const q = useDiscussions({ paper_id: paperId });
  if (!q.data?.discussions.length) return null;
  return (
    <section className="flex flex-col gap-1.5" aria-label="Discussions with this paper" data-testid="paper-discussions">
      <h3 className="text-[13px]">Discussions with this paper</h3>
      <DiscussionList filter={{ paper_id: paperId }} />
    </section>
  );
}
