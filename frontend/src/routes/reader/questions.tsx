/** Note a question or experiment idea while reading: from a selection (the passage becomes its source) or
 * from the panel's Questions tab. Each one goes to the Research board, tied to this paper and, by default,
 * the path it's read for. */
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, HelpCircle, MapPin, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Kbd, Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { CheckboxField, ErrorText } from "../../components/ui/field";
import { Popover, type Anchor } from "../../components/ui/popover";
import { AnswersLine } from "../../components/research/Answers";
import { VerdictPill } from "../../components/research/Findings";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { useToast } from "../../components/toast";
import { dayLabel } from "../../lib/journal";
import { reader, type ReaderSettings } from "../../lib/library";
import { bank, type ItemKind, type ItemStage, type QuestionGroup } from "../../lib/passes";
import type { Tone } from "../../components/ui/pill";
import { ReadingFor } from "./ReadingFor";
import { useReader } from "./store";
import { cn } from "../../lib/utils";

const ICON = { size: 15, strokeWidth: 1.6 } as const;

/** This paper's questions and ideas (with every live path, for the form's path list). */
export function usePaperItems(paperId: number) {
  return useQuery({ queryKey: ["bank", "paper", paperId], queryFn: () => bank.list({ paper_id: paperId }) });
}

/** The one form for noting a question in the reader: in the selection menu (with the quote and Back) and
 * at the top of the Questions tab. Enter saves; Shift+Enter is a new line; Esc goes back when it can. */
export function QuestionForm({
  paperId,
  pathId,
  page,
  quote,
  anchor,
  annotationId,
  onSaved,
  onBack,
}: {
  paperId: number;
  /** The path the paper is read for: the default. */
  pathId: string | null;
  /** 1-based page the question was noted on. */
  page: number;
  quote?: string;
  /** M13: the selection it's noted from, so its passage gets a mark (a new pin)… */
  anchor?: { page: number; rects: number[][] };
  /** …or a passage that already has questions: this one shares its pin ("Add another question") */
  annotationId?: string;
  onSaved: (kind: ItemKind) => void;
  onBack?: () => void;
}) {
  const qc = useQueryClient();
  const paths = usePaperItems(paperId).data?.all_paths ?? [];
  const [text, setText] = useState("");
  const [kind, setKind] = useState<ItemKind>("question");
  const [path, setPath] = useState<string>(pathId ?? "");
  const back = useRef(onBack);
  back.current = onBack;
  useEffect(() => {
    if (!onBack) return;
    // before the popover's own Esc (which closes it): back to the actions instead
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        back.current?.();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onBack]);
  const create = useMutation({
    mutationFn: () =>
      bank.create({
        kind,
        text: text.trim(),
        path_id: path || null,
        source_paper_id: paperId,
        source_key: `rd:${page}`,
        source_quote: quote ?? null,
        paper_ids: [paperId],
        anchor: anchor ?? null,
        annotation_id: annotationId ?? null,
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["bank"] });
      setText("");
      onSaved(kind);
    },
  });
  const save = () => {
    if (text.trim() && !create.isPending) create.mutate();
  };
  return (
    <div className="flex flex-col gap-2" data-testid="question-form">
      {quote && <blockquote className="line-clamp-2 border-l-[3px] border-accent pl-2 font-paper text-[13px] italic text-muted">“{quote}”</blockquote>}
      <textarea
        aria-label="New question"
        autoFocus={Boolean(onBack)}
        rows={3}
        value={text}
        maxLength={4000}
        placeholder={quote ? "Your question about this passage" : "A question or experiment idea from this paper"}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            save();
          }
        }}
        className="w-full"
      />
      <div className="flex flex-wrap items-center gap-1.5">
        <Segmented
          label="Kind"
          value={kind}
          onChange={setKind}
          options={[
            { value: "question", label: "Question" },
            { value: "experiment", label: "Experiment" },
          ]}
        />
        <select aria-label="Path" value={path} onChange={(e) => setPath(e.target.value)} className="!h-[30px] !w-auto min-w-0 max-w-[150px] !text-[12.5px]">
          <option value="">No path</option>
          {paths.map((p) => (
            <option key={p.id} value={p.id}>
              {p.title}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-auto text-[11.5px] text-muted">{onBack ? "Enter to save · Esc to go back" : "Enter to save"}</span>
        {onBack && (
          <Button size="sm" variant="ghost" onClick={onBack}>
            Back
          </Button>
        )}
        <Button size="sm" variant="primary" onClick={save} disabled={!text.trim() || create.isPending}>
          <HelpCircle {...ICON} /> Save
        </Button>
      </div>
      <ErrorText error={create.error} />
    </div>
  );
}

/** After saving: a toast that stays out of the way, with Show to open the panel's Questions tab. */
export function useQuestionSaved() {
  const toast = useToast((s) => s.show);
  const setPanel = useReader((s) => s.setPanel);
  return (kind: ItemKind) => toast(kind === "experiment" ? "Experiment idea saved" : "Question saved", { label: "Show", run: () => setPanel("questions") });
}

/** The panel's Questions tab: write one without selecting anything, and see this paper's list. */
export function QuestionsTab({ paperId, pathId, page }: { paperId: number; pathId: string | null; page: number }) {
  const q = usePaperItems(paperId);
  const showOnPage = useReader((s) => s.showOnPage);
  const flashItem = useReader((s) => s.flashItem);
  const [flashing, setFlashing] = useState<string | null>(null);
  // a row of the passage card asked to show its question here: scroll to it and flash it
  useEffect(() => {
    if (!flashItem) return;
    const t0 = setTimeout(() => {
      document.querySelector(`[data-testid=reader-question][data-item="${flashItem.id}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      setFlashing(flashItem.id);
    }, 60);
    const t1 = setTimeout(() => setFlashing(null), 1600);
    return () => (clearTimeout(t0), clearTimeout(t1));
  }, [flashItem]);
  const toast = useToast((s) => s.show);
  const navigate = useNavigate();
  const readFor = useSearch({ from: "/read/$paperId" }).item;
  const title = useQuery({ queryKey: ["reader", paperId], queryFn: () => reader.boot(paperId) }).data?.paper.title ?? "";
  const items = q.data?.items ?? [];
  return (
    <>
      {readFor && <ReadingFor itemId={readFor} paperId={paperId} paperTitle={title} />}
      <QuestionMarksToggle />
      <QuestionForm paperId={paperId} pathId={pathId} page={page} onSaved={(k) => toast(k === "experiment" ? "Experiment idea saved" : "Question saved")} />
      <QueryState pending={q.isPending} error={q.error}>
        {items.length === 0 ? (
          <p className="text-[13px] text-muted">No questions from this paper yet. Select text and choose Note a question (q), or write one above.</p>
        ) : (
          <ul className="flex flex-col gap-1.5" aria-label="This paper's questions">
            {items.map((i) => (
              <li key={i.id} data-item={i.id} className={cn("flex flex-col gap-1 rounded-md border border-line p-2 text-[13px]", flashing === i.id && "pp-qitem-flash")} data-testid="reader-question">
                {i.quote && <blockquote className="line-clamp-2 border-l-[3px] border-accent pl-2 font-paper text-[12.5px] italic text-muted">“{i.quote}”</blockquote>}
                <Link to="/research" search={{ item: i.id }} className="whitespace-pre-wrap hover:text-accent">
                  {i.text}
                </Link>
                <span className="flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted">
                  <Pill tone={i.kind === "experiment" ? "warn" : "acc"}>{i.kind === "experiment" ? "experiment idea" : "question"}</Pill>
                  <span>
                    {i.stage} · {dayLabel(i.created_at)}
                  </span>
                  {i.source?.label && <span>· {i.source.label}</span>}
                  {i.findings.length > 0 && <VerdictPill f={i.findings[i.findings.length - 1]} />}
                  {i.annotation_id && !i.pin_orphaned && i.stage !== "dropped" && (
                    <button type="button" className="ml-auto inline-flex items-center gap-0.5 text-accent hover:underline" aria-label="Show on page" onClick={() => showOnPage(i.id)}>
                      <MapPin size={12} strokeWidth={1.8} aria-hidden /> Show on page
                    </button>
                  )}
                </span>
                {i.annotation_id && i.pin_orphaned && <span className="text-[11.5px] italic text-muted">Passage not found in this version</span>}
                {i.stage !== "dropped" && <AnswersLine item={i} compact onOpen={() => void navigate({ to: "/research", search: { item: i.id, answers: 1 } })} />}
              </li>
            ))}
          </ul>
        )}
      </QueryState>
      <Link to="/research" className="text-[12px] text-muted hover:text-accent">
        All your questions are on the Research board →
      </Link>
    </>
  );
}


/** "Show question marks on the page" (M13 §13.1 11): this one setting, saved straight away, in the
 * Questions tab and Preferences → Reader. */
export function QuestionMarksToggle() {
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["reader-settings"], queryFn: reader.settings });
  const on = settings.data?.question_marks ?? true;
  const save = useMutation({
    mutationFn: (v: boolean) => reader.setQuestionMarks(v),
    onMutate: (v) => qc.setQueryData<ReaderSettings>(["reader-settings"], (old) => (old ? { ...old, question_marks: v } : old)),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["reader-settings"] }),
  });
  return (
    <div className="flex flex-col gap-1">
      <CheckboxField label="Show question marks on the page" checked={on} disabled={!settings.data} onChange={(v) => save.mutate(v)} />
      <ErrorText error={save.error} />
    </div>
  );
}

const STAGE_TONE: Record<ItemStage, Tone> = { open: "neutral", exploring: "warn", testing: "warn", answered: "good", dropped: "neutral" };

/** The passage card (M13 §13.1 7): every question noted from one passage, each its own entry, and Add
 * another question, which saves a new independent one on the same passage and keeps the card open. */
export function PassageCard({
  anchor,
  group,
  paperId,
  pathId,
  startAdding,
  onClose,
}: {
  anchor: Anchor;
  group: QuestionGroup;
  paperId: number;
  pathId: string | null;
  startAdding?: boolean;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const showItem = useReader((s) => s.showItem);
  const [adding, setAdding] = useState(Boolean(startAdding));
  // the group's oldest pin: "Add another" shares it
  const pin = group.group_id;
  const n = group.items.length;
  useEffect(() => {
    if (adding) return;
    // q, with no live selection, opens Add another (a selection's q stays Note a question)
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key !== "q" || e.metaKey || e.ctrlKey || e.altKey || t.closest("input, textarea, select, [contenteditable]")) return;
      if (!window.getSelection()?.isCollapsed) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setAdding(true);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [adding]);
  return (
    <Popover anchor={anchor} onClose={onClose} label="Questions on this passage" width={330} autoFocus={!adding} className="gap-2 p-2.5">
      {adding ? (
        <QuestionForm paperId={paperId} pathId={pathId} page={group.page0 + 1} quote={group.quote ?? undefined} annotationId={pin} onBack={() => setAdding(false)} onSaved={() => setAdding(false)} />
      ) : (
        <>
          <div className="flex items-center gap-1.5 text-[12px] text-muted">
            <HelpCircle size={14} strokeWidth={1.8} className="text-[var(--pp-q-ui)]" aria-hidden />
            <strong className="text-[12.5px] font-semibold text-fg">
              {n} question{n === 1 ? "" : "s"} on this passage
            </strong>
            <span className="ml-auto">p. {group.page0 + 1}</span>
          </div>
          {group.quote && <blockquote className="line-clamp-2 border-l-[3px] border-[var(--pp-q-ui)] pl-2 font-paper text-[12.5px] italic text-muted">“{group.quote}”</blockquote>}
          <ul className="flex flex-col" aria-label="Questions on this passage">
            {group.items.map((i) => (
              <li key={i.id} className="grid grid-cols-[16px_minmax(0,1fr)] gap-2 border-t border-line py-1.5" data-testid="passage-question">
                <span className="mt-0.5 text-[var(--pp-q-ui)]" aria-hidden>
                  {i.kind === "experiment" ? <FlaskConical size={14} strokeWidth={1.8} /> : <HelpCircle size={14} strokeWidth={1.8} />}
                </span>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <button type="button" className="line-clamp-2 text-left text-[13px] hover:text-accent" title="Show it in the Questions tab" onClick={() => (onClose(), showItem(i.id))}>
                    {i.text}
                  </button>
                  <span className="flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted">
                    <Pill tone={STAGE_TONE[i.stage]}>{i.stage}</Pill>
                    {i.kind === "experiment" && <span>experiment idea</span>}
                    <Link to="/research" search={{ item: i.id }} className="text-accent hover:underline">
                      Open
                    </Link>
                    {i.kind === "question" && (
                      <button type="button" className="inline-flex items-center gap-0.5 text-accent hover:underline" onClick={() => void navigate({ to: "/research", search: { item: i.id, answers: 1 } })}>
                        <Search size={11} strokeWidth={2} aria-hidden /> Find answers
                      </button>
                    )}
                  </span>
                </div>
              </li>
            ))}
          </ul>
          <div className="flex border-t border-line pt-2">
            <Button size="sm" onClick={() => setAdding(true)} data-autofocus>
              <HelpCircle {...ICON} /> Add another question <Kbd>q</Kbd>
            </Button>
          </div>
        </>
      )}
    </Popover>
  );
}
