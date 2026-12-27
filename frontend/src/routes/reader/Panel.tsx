import { useMutation, useQuery } from "@tanstack/react-query";
import { Trash2, X } from "lucide-react";
import { useEffect } from "react";
import { BackBar, TagSwatch } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Label } from "../../components/ui/card";
import { reader, type Annotation, type HighlightTag, type Section } from "../../lib/library";
import { cn } from "../../lib/utils";
import { ThreadsTab, ThreadView, type AnswerEdit } from "./ask";
import { useNavigate } from "@tanstack/react-router";
import { PassAccordion } from "../../components/path/Passes";
import { isPassLocked } from "../../components/path/passOrder";
import { ApiError } from "../../lib/api";
import { qa } from "../../lib/qa";
import { PrimaryControl } from "../../components/path/Primary";
import { QueryState } from "../../components/ui/state";
import { passOf, usePaperPasses } from "../../lib/passes";
import { tagColor } from "./overlays";
import { useReader, type PanelTab } from "./store";
import { useSteps } from "../../lib/steps";
import { ReopenedNotice, StepCards } from "./steps";
import { QuestionsTab, usePaperItems } from "./questions";

const TABS: { id: PanelTab; label: string }[] = [
  { id: "notes", label: "Notes" },
  { id: "outline", label: "Outline" },
  { id: "threads", label: "Threads" },
  { id: "passes", label: "Passes" },
  { id: "questions", label: "Questions" },
];

/** The reader's right panel: Notes, Outline, Threads, the five Passes (M7) and this paper's Questions. */
export function Panel({
  paperId,
  anns,
  tags,
  sections,
  fileId,
  page,
  pathId,
  onJump,
  onJumpPage,
  onChanged,
}: {
  paperId: number;
  anns: Annotation[];
  tags: HighlightTag[];
  sections: Section[];
  fileId: number;
  page: number;
  /** The path the paper is read for (the reader's node), if any: whose pass 2 dimensions to show. */
  pathId: string | null;
  onJump: (a: Annotation) => void;
  onJumpPage: (page0: number) => void;
  onChanged: () => void;
}) {
  const panel = useReader((s) => s.panel);
  const setPanel = useReader((s) => s.setPanel);
  const steps = useSteps(paperId, pathId).data;
  const asked = usePaperItems(paperId).data?.items.length ?? 0;
  const answerEdit = useAnswerEdit(paperId, pathId);
  if (!panel) return null;
  return (
    <aside aria-label="Reader panel" className="flex w-[340px] shrink-0 flex-col border-l border-line bg-surface max-[900px]:absolute max-[900px]:inset-y-0 max-[900px]:right-0 max-[900px]:z-[20] max-[900px]:shadow-[var(--shadow)]">
      {/* the tabs scroll sideways when their badges make them too wide; the close button sits outside that
          scroller so it's always on screen (Focus hides the header buttons that toggle the panel) */}
      <div className="flex items-stretch border-b border-line">
      <nav className="tabs min-w-0 flex-1 gap-0 border-b-0 px-1 [&>button]:px-[5px] [&>button]:text-[12px]" aria-label="Panel">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            className={cn(panel === t.id && "on")}
            aria-current={panel === t.id ? "page" : undefined}
            onClick={() => setPanel(t.id)}
          >
            {t.label}
            {t.id === "questions" && asked > 0 && <span className="ml-1 rounded-full bg-accent-weak px-1.5 text-[11px] text-accent">{asked}</span>}
            {t.id === "passes" && steps?.primary && <span className={cn("ml-1 rounded-full px-1.5 text-[11px]", steps.passes.next === null ? "bg-good-weak text-good" : "bg-accent-weak text-accent")}>{steps.passes.done}/5</span>}
          </button>
        ))}
      </nav>
        <Button variant="ghost" size="sm" className="mx-1 shrink-0 self-center !px-1" aria-label="Close panel" title="Close panel (Esc in focus)" onClick={() => setPanel(null)}>
          <X size={15} strokeWidth={1.7} />
        </Button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
        {panel === "notes" ? (
          <Notes anns={anns.filter((a) => a.kind !== "thread")} tags={tags} fileId={fileId} onJump={onJump} onChanged={onChanged} />
        ) : panel === "threads" ? (
          <ThreadsTab paperId={paperId} onJumpPage={onJumpPage} answerEdit={answerEdit} />
        ) : panel === "passes" ? (
          <PassesTab paperId={paperId} pathId={pathId} page0={page - 1} onJumpPage={onJumpPage} answerEdit={answerEdit} />
        ) : panel === "questions" ? (
          <QuestionsTab paperId={paperId} pathId={pathId} page={page} />
        ) : (
          <Outline sections={sections} page={page} onJumpPage={onJumpPage} />
        )}
      </div>
    </aside>
  );
}

function Notes({ anns, tags, fileId, onJump, onChanged }: { anns: Annotation[]; tags: HighlightTag[]; fileId: number; onJump: (a: Annotation) => void; onChanged: () => void }) {
  const live = anns.filter((a) => !a.is_orphaned);
  const orphans = anns.filter((a) => a.is_orphaned);
  if (!anns.length)
    return (
      <Callout>
        Select text to highlight it or add a note. Use the area tool (<b>A</b>) for figures and equations.
      </Callout>
    );
  return (
    <>
      <ul className="flex flex-col gap-1.5" aria-label="Annotations">
        {live.map((a) => (
          <li key={a.id}>
            <button type="button" onClick={() => onJump(a)} className="flex w-full flex-col gap-1 rounded-md border border-line p-2 text-left hover:bg-surface-2">
              <span className="flex items-center gap-2 text-xs text-muted">
                <TagSwatch color={tagColor(a, tags)} name={tags.find((t) => t.id === a.tag)?.name ?? a.kind} size={10} />
                <span className="ml-auto">p. {a.page + 1}</span>
              </span>
              {a.kind === "area" && a.has_image && <img src={reader.imageUrl(fileId, a.id, a.updated_at)} alt="" className="max-h-24 self-start rounded border border-line" />}
              {a.quote && <span className="line-clamp-3 font-paper text-[13px]">{a.quote}</span>}
              {a.note_md && <span className="line-clamp-3 text-[12.5px] text-muted">✎ {a.note_md}</span>}
            </button>
          </li>
        ))}
      </ul>
      {orphans.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <Label>Not found in this version</Label>
          <p className="text-xs text-muted">The PDF changed and these passages couldn't be found again. Your notes are kept here.</p>
          <ul className="flex flex-col gap-1.5" aria-label="Orphaned annotations">
            {orphans.map((a) => (
              <Orphan key={a.id} a={a} fileId={fileId} tags={tags} onChanged={onChanged} />
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

function Orphan({ a, fileId, tags, onChanged }: { a: Annotation; fileId: number; tags: HighlightTag[]; onChanged: () => void }) {
  const remove = useMutation({ mutationFn: () => reader.remove(fileId, a.id), onSuccess: onChanged });
  return (
    <li className="flex items-start gap-2 rounded-md border border-dashed border-line p-2">
      <TagSwatch color={tagColor(a, tags)} size={10} />
      <div className="min-w-0 flex-1">
        {a.quote && <div className="line-clamp-3 font-paper text-[13px] text-muted">{a.quote}</div>}
        {a.note_md && <div className="text-[12.5px]">✎ {a.note_md}</div>}
      </div>
      <Button size="sm" variant="ghost" aria-label="Delete orphaned annotation" onClick={() => remove.mutate()} disabled={remove.isPending}>
        <Trash2 size={14} strokeWidth={1.6} />
      </Button>
    </li>
  );
}

function Outline({ sections, page, onJumpPage }: { sections: Section[]; page: number; onJumpPage: (p: number) => void }) {
  if (!sections.length) return <Callout>No sections were found in this paper.</Callout>;
  const current = [...sections].reverse().find((s) => s.page <= page - 1);
  return (
    <ul className="flex flex-col" aria-label="Sections">
      {sections.map((s) => (
        <li key={s.id}>
          <button
            type="button"
            onClick={() => onJumpPage(s.page)}
            aria-current={current?.id === s.id ? "location" : undefined}
            className={cn(
              "flex w-full items-baseline gap-2 rounded-md py-1 pr-2 text-left text-[13px] hover:bg-surface-2",
              current?.id === s.id && "bg-accent-weak text-accent hover:bg-accent-weak",
            )}
            style={{ paddingLeft: 8 + (s.level - 1) * 12 }}
          >
            <span className="min-w-0 flex-1">{s.title}</span>
            <span className="text-xs text-muted">{s.page + 1}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** A pass review's Edit answer in the reader (M14b §14.6): offered only when that answer's box is in this
 * reader's Passes tab (the question is still in the pass, the pass is open, and pass 2 is this path's). */
function useAnswerEdit(paperId: number, pathId: string | null): AnswerEdit {
  const d = usePaperPasses(paperId, pathId).data;
  const s = useSteps(paperId, pathId).data;
  return (item, thread) => {
    if (!d || item.removed || !thread.pass_no) return null;
    const n = passOf(item.key);
    if (isPassLocked(d.strip, n, Boolean(s?.primary))) return null;
    if (n === 2 && (!d.path || d.path.id !== thread.path_id)) return null;
    return () => useReader.getState().editAnswer(thread.id, item.key);
  };
}

/** "← Back to Pass N review" after the reader's Edit answer; dropped if that review was deleted meanwhile. */
function BackToReview({ threadId }: { threadId: string }) {
  const leave = useReader((s) => s.leaveAnswer);
  const q = useQuery({ queryKey: ["thread", threadId], queryFn: () => qa.thread(threadId) });
  const gone = q.error instanceof ApiError && q.error.status === 404;
  useEffect(() => {
    if (gone) leave(false);
  }, [gone]);
  if (gone) return null;
  return (
    <BackBar onBack={() => leave(true)} testId="back-to-review" className="-mx-3 -mt-3">
      Back to {q.data?.pass_no ? `Pass ${q.data.pass_no} review` : "the review"}
    </BackBar>
  );
}

/** The five passes (M7 §7.2), or the pass review being discussed ("Discuss this pass"). */
function PassesTab({ paperId, pathId, page0, onJumpPage, answerEdit }: { paperId: number; pathId: string | null; page0: number; onJumpPage: (page0: number) => void; answerEdit: AnswerEdit }) {
  const passThread = useReader((s) => s.passThread);
  const openPassThread = useReader((s) => s.openPassThread);
  const returnTo = useReader((s) => s.returnPassThread);
  const navigate = useNavigate();
  const q = usePaperPasses(paperId, pathId);
  const s = useSteps(paperId, pathId).data;
  if (passThread) return <ThreadView key={passThread} id={passThread} paperId={paperId} onBack={() => openPassThread(null)} onJumpPage={onJumpPage} answerEdit={answerEdit} />;
  const d = q.data;
  const primary = d && (d.path?.state === "primary" || (!pathId && d.primary_on.length > 0));
  const wide = (pass?: number) => void navigate({ to: "/read/$paperId/passes", params: { paperId: String(paperId) }, search: { ...(d?.path ? { path: d.path.id } : {}), ...(pass ? { pass } : {}) } });
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {d && (
        <div className="flex flex-col gap-3">
          {returnTo && <BackToReview threadId={returnTo} />}
          {primary ? (
            <Callout>
              Primary paper. Your answers are yours: the tutor reviews them when you ask, and never fills them in. Select text in an answer to send it to your <b>Research</b> board.
            </Callout>
          ) : (
            <Callout>
              <div className="flex flex-col items-start gap-2">
                <span>
                  {d.path?.state === "suggested" ? "PaperPath suggests this paper as primary on this path. " : ""}Primary papers are read in five passes: claim, mechanism, challenge, one core mechanism in code, critique. You can answer here anyway.
                </span>
                {d.path && <PrimaryControl pathId={d.path.id} paperId={paperId} state={d.path.state} />}
              </div>
            </Callout>
          )}
          {s && <ReopenedNotice s={s} />}
          <div data-card="passes">
            <PassAccordion data={d} onWide={wide} inOrder={Boolean(s?.primary)} />
          </div>
          <Button onClick={() => wide()} className="justify-center">
            Open the wide view
          </Button>
          {s && <StepCards s={s} page0={page0} title={d.title} />}
        </div>
      )}
    </QueryState>
  );
}
