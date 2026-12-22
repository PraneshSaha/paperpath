/** Note a question or experiment idea while reading: from a selection (the passage becomes its source) or
 * from the panel's Questions tab. Each one goes to the Research board, tied to this paper and, by default,
 * the path it's read for. */
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { HelpCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { ErrorText } from "../../components/ui/field";
import { AnswersLine } from "../../components/research/Answers";
import { VerdictPill } from "../../components/research/Findings";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { useToast } from "../../components/toast";
import { dayLabel } from "../../lib/journal";
import { reader } from "../../lib/library";
import { bank, type ItemKind } from "../../lib/passes";
import { ReadingFor } from "./ReadingFor";
import { useReader } from "./store";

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
  onSaved,
  onBack,
}: {
  paperId: number;
  /** The path the paper is read for: the default. */
  pathId: string | null;
  /** 1-based page the question was noted on. */
  page: number;
  quote?: string;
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
  const toast = useToast((s) => s.show);
  const navigate = useNavigate();
  const readFor = useSearch({ from: "/read/$paperId" }).item;
  const title = useQuery({ queryKey: ["reader", paperId], queryFn: () => reader.boot(paperId) }).data?.paper.title ?? "";
  const items = q.data?.items ?? [];
  return (
    <>
      {readFor && <ReadingFor itemId={readFor} paperId={paperId} paperTitle={title} />}
      <QuestionForm paperId={paperId} pathId={pathId} page={page} onSaved={(k) => toast(k === "experiment" ? "Experiment idea saved" : "Question saved")} />
      <QueryState pending={q.isPending} error={q.error}>
        {items.length === 0 ? (
          <p className="text-[13px] text-muted">No questions from this paper yet. Select text and choose Note a question (q), or write one above.</p>
        ) : (
          <ul className="flex flex-col gap-1.5" aria-label="This paper's questions">
            {items.map((i) => (
              <li key={i.id} className="flex flex-col gap-1 rounded-md border border-line p-2 text-[13px]" data-testid="reader-question">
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
                </span>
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
