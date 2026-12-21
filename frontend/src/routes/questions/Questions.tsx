/** The question bank (docs/phases/M7.md §7.4): research questions and experiment ideas across paths, from
 * passes, open problems, or typed. M8: build a path toward one. M9a: start an experiment from one. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { DiscussDrawer } from "../../components/discussion/DiscussDrawer";
import { StartExperimentDrawer } from "../../components/journal/StartExperiment";
import { useDiscussions, type DiscussionRow } from "../../lib/discussions";
import { ExtendQuestionDrawer } from "../../components/path/Onward";
import { PaperSearch } from "../../components/PaperSearch";
import { useToast } from "../../components/toast";
import { Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { Page } from "../../components/ui/page";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { bank, type ItemKind, type ItemList, type ItemStage, type ItemStatus, type ResearchItem } from "../../lib/passes";

const STAGES: ItemStage[] = ["open", "exploring", "testing", "answered", "dropped"];
const STATUSES: ItemStatus[] = ["open", "answered", "dropped"];
const cap = (s: string) => s[0].toUpperCase() + s.slice(1);
const short = (t: string) => t.split(":")[0];

export function QuestionsPage() {
  const talks = useDiscussions({ kind: "question" }).data?.discussions ?? [];
  const [stage, setStage] = useState<"all" | ItemStage>("all");
  const [kind, setKind] = useState<"all" | ItemKind>("all");
  const [pathId, setPathId] = useState("");
  const [creating, setCreating] = useState(false);
  const [extending, setExtending] = useState<string | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  // counts come from the unfiltered-by-stage list so every segment shows its number
  const q = useQuery({
    queryKey: ["bank", kind, pathId],
    queryFn: () => bank.list({ kind: kind === "all" ? undefined : kind, path_id: pathId || undefined }),
  });
  const items = (q.data?.items ?? []).filter((i) => stage === "all" || i.stage === stage);
  return (
    <Page
      title="Questions"
      subtitle="Questions and experiment ideas from your reading, across all your paths. They come from your passes, from open problems, or from you."
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            label="Stage"
            value={stage}
            onChange={setStage}
            options={(["all", ...STAGES] as const).map((s) => ({ value: s, label: `${cap(s)} ${q.data?.counts[s] ?? 0}` }))}
          />
          <Segmented
            label="Kind"
            value={kind}
            onChange={setKind}
            options={[
              { value: "all", label: "All" },
              { value: "question", label: "Questions" },
              { value: "experiment", label: "Experiment ideas" },
            ]}
          />
          <select aria-label="Path" value={pathId} onChange={(e) => setPathId(e.target.value)} className="!w-auto max-w-[220px]">
            <option value="">All paths</option>
            {(q.data?.paths ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </div>
        <Button variant="primary" onClick={() => setCreating(true)} data-testid="new-item">
          New question
        </Button>
      </div>
      {creating && <NewItemForm paths={q.data?.all_paths ?? []} onDone={() => setCreating(false)} />}
      <QueryState pending={q.isPending} error={q.error}>
        <div className="flex flex-col gap-2.5" data-testid="bank-list">
          {items.length ? (
            items.map((i) => <ItemCard key={i.id} item={i} talks={talks.filter((t) => t.item_id === i.id)} onExtend={() => setExtending(i.id)} onStart={() => setStarting(i.id)} />)
          ) : (
            <Card>
              <p className="m-0 text-muted">
                {q.data?.items.length
                  ? "Nothing here with these filters."
                  : "No questions yet. Select text in a pass answer and send it here, add an open problem from a path's last stage, or write one with New question."}
              </p>
            </Card>
          )}
        </div>
      </QueryState>
      <ExtendQuestionDrawer itemId={extending} onClose={() => setExtending(null)} />
      <StartExperimentDrawer open={starting !== null} itemId={starting} onClose={() => setStarting(null)} />
    </Page>
  );
}

function useRefresh() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: ["bank"] });
}

function NewItemForm({ paths, onDone }: { paths: ItemList["paths"]; onDone: () => void }) {
  const refresh = useRefresh();
  const toast = useToast((s) => s.show);
  const [text, setText] = useState("");
  const [kind, setKind] = useState<ItemKind>("question");
  const [pathId, setPathId] = useState("");
  const create = useMutation({
    mutationFn: () => bank.create({ kind, text: text.trim(), path_id: pathId || null }),
    onSuccess: () => (refresh(), toast("Added"), onDone()),
  });
  return (
    <Card>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) create.mutate();
        }}
      >
        <Field label="Question or idea" htmlFor="bank-text">
          <textarea id="bank-text" rows={3} value={text} onChange={(e) => setText(e.target.value)} autoFocus placeholder="e.g. Does the predictor need action conditioning when the camera moves?" />
        </Field>
        <div className="flex flex-wrap items-end gap-3">
          <Segmented
            label="Kind"
            value={kind}
            onChange={setKind}
            options={[
              { value: "question", label: "Question" },
              { value: "experiment", label: "Experiment idea" },
            ]}
          />
          <Field label="Path (optional)" htmlFor="bank-path">
            <select id="bank-path" value={pathId} onChange={(e) => setPathId(e.target.value)}>
              <option value="">None</option>
              {paths.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
          </Field>
          <div className="ml-auto flex gap-1.5">
            <Button variant="ghost" onClick={onDone}>
              Cancel
            </Button>
            <Button variant="primary" type="submit" disabled={!text.trim() || create.isPending}>
              Add
            </Button>
          </div>
        </div>
        <ErrorText error={create.error} />
      </form>
    </Card>
  );
}

function ItemCard({ item, talks, onExtend, onStart }: { item: ResearchItem; talks: DiscussionRow[]; onExtend: () => void; onStart: () => void }) {
  const refresh = useRefresh();
  const [discuss, setDiscuss] = useState(false);
  const [notesOpen, setNotesOpen] = useState(Boolean(item.notes));
  const [notes, setNotes] = useState(item.notes);
  const [linking, setLinking] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const update = useMutation({ mutationFn: (b: Parameters<typeof bank.update>[1]) => bank.update(item.id, b), onSuccess: refresh });
  const unlink = useMutation({ mutationFn: (pid: number) => bank.unlinkPaper(item.id, pid), onSuccess: refresh });
  const remove = useMutation({ mutationFn: () => bank.remove(item.id), onSuccess: refresh });
  const src = item.source;
  return (
    <Card className="flex flex-col gap-2" data-testid="bank-item">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Pill tone={item.kind === "experiment" ? "warn" : "acc"}>{item.kind === "experiment" ? "experiment idea" : "question"}</Pill>
          <span className="text-xs text-muted">
            {src?.paper_id && src.paper_title ? (
              <Link to="/read/$paperId" params={{ paperId: String(src.paper_id) }} className="hover:underline">
                {short(src.paper_title)}
              </Link>
            ) : null}
            {src?.label ? `${src.paper_title ? " · " : ""}${src.label}` : !src ? "Written by you" : ""}
            {item.path ? ` · ${item.path.title}` : ""}
          </span>
        </div>
        <select aria-label="Status" value={item.status} onChange={(e) => update.mutate({ status: e.target.value as ItemStatus })} className="!w-auto" data-testid="item-status">
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </div>
      <p className="m-0 text-[14.5px]">{item.text}</p>
      {item.quote && item.quote !== item.text && <p className="quote-line m-0">“{item.quote}”</p>}
      <div className="flex flex-wrap items-center gap-1.5">
        {item.papers.map((p) => (
          <Pill key={p.id} wrap className="max-w-full">
            <Link to="/read/$paperId" params={{ paperId: String(p.id) }} className="hover:underline">
              {short(p.title)}
            </Link>
            <button type="button" aria-label={`Unlink ${p.title}`} className="text-muted hover:text-fg" onClick={() => unlink.mutate(p.id)}>
              ×
            </button>
          </Pill>
        ))}
        <Button size="sm" variant="ghost" onClick={() => setLinking((v) => !v)}>
          + Link paper
        </Button>
        <span className="flex-1" />
        {item.child ? (
          <span className="flex min-w-0 max-w-[320px] items-baseline gap-1 text-[13px] text-muted" data-testid="item-child" title={item.child.title}>
            <span className="shrink-0">Path:</span>
            <Link to="/paths/$pathId" params={{ pathId: item.child.id }} className="truncate text-accent hover:underline">
              {item.child.title || "Building…"}
            </Link>
          </span>
        ) : (
          <Button size="sm" onClick={onExtend} data-testid="item-extend">
            Extend path from this
          </Button>
        )}
        {item.experiments.map((e) => (
          <span key={e.id} className="flex min-w-0 max-w-[320px] items-baseline gap-1 text-[13px] text-muted" data-testid="item-experiment" title={e.title}>
            <span className="shrink-0">Experiment:</span>
            <Link to="/journal/$expId" params={{ expId: e.id }} className="truncate text-accent hover:underline">
              {e.title}
            </Link>
          </span>
        ))}
        <Button size="sm" onClick={onStart} data-testid="item-start">
          Start experiment
        </Button>
        <Button size="sm" onClick={() => setDiscuss(true)} data-testid="item-discuss">
          Discuss…
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setNotesOpen((v) => !v)} aria-expanded={notesOpen}>
          Notes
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
          <Button size="sm" variant="ghost" aria-label="Delete" onClick={() => setConfirm(true)}>
            <Trash2 size={14} strokeWidth={1.6} />
          </Button>
        )}
      </div>
      {talks.length > 0 && (
        <span className="flex flex-wrap items-baseline gap-x-2 text-[13px] text-muted" data-testid="item-discussions">
          Discussions:
          {talks.map((t) => (
            <Link key={t.id} to="/discussions/$id" params={{ id: t.id }} className="text-accent hover:underline">
              {t.title} ({t.turns} turn{t.turns === 1 ? "" : "s"})
            </Link>
          ))}
        </span>
      )}
      <DiscussDrawer open={discuss} onClose={() => setDiscuss(false)} kind="question" itemId={item.id} title={item.text.length <= 80 ? item.text : undefined} heading={item.kind === "experiment" ? "Discuss this idea" : "Discuss this question"} />
      {linking && <LinkPaper item={item} onDone={() => (setLinking(false), refresh())} />}
      {notesOpen && (
        <textarea
          aria-label="Notes"
          rows={3}
          value={notes}
          placeholder="What you've found so far, where to look next…"
          onChange={(e) => setNotes(e.target.value)}
          onBlur={() => notes !== item.notes && update.mutate({ notes })}
        />
      )}
      <ErrorText error={update.error ?? unlink.error ?? remove.error} />
    </Card>
  );
}

function LinkPaper({ item, onDone }: { item: ResearchItem; onDone: () => void }) {
  const link = useMutation({ mutationFn: (pid: number) => bank.linkPaper(item.id, pid), onSuccess: onDone });
  return <PaperSearch onPick={(pid) => link.mutate(pid)} exclude={item.papers.map((p) => p.id)} error={link.error} />;
}
