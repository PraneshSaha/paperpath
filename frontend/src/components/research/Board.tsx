/** The Board (docs/phases/M11.md §11.5): questions and experiment ideas by where they stand. Open (exploring
 * ones included: a path was built from them), Testing, Answered, Dropped. Tick several and test them in one
 * experiment; open one for everything about it. */
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { useDiscussions } from "../../lib/discussions";
import { bank, type ItemKind, type ItemStage, type ResearchItem } from "../../lib/passes";
import { cn } from "../../lib/utils";
import { ExtendQuestionDrawer } from "../path/Onward";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Drawer } from "../ui/drawer";
import { Pill } from "../ui/pill";
import { QueryState } from "../ui/state";
import { AnswersDrawer, AnswersLine } from "./Answers";
import { FindingDrawer, type FindingTarget } from "./FindingForm";
import { VerdictPill } from "./Findings";
import { ItemCard, NewItemForm, RaisedBy } from "./ItemCard";

const COLUMNS: { id: string; label: string; stages: ItemStage[]; empty: string }[] = [
  { id: "open", label: "Open", stages: ["open", "exploring"], empty: "Nothing open. Note questions while you read, or add one." },
  { id: "testing", label: "Testing", stages: ["testing"], empty: "Tick questions and test them in an experiment." },
  { id: "answered", label: "Answered", stages: ["answered"], empty: "Record a finding that answers a question, or mark one answered." },
  { id: "dropped", label: "Dropped", stages: ["dropped"], empty: "Nothing dropped." },
];

export function Board({
  paperId,
  creating,
  onCreated,
  openItem,
  onOpenItem,
  answersFor,
  onAnswers,
}: {
  paperId: number | null;
  creating: boolean;
  onCreated: () => void;
  openItem: string | null;
  onOpenItem: (id: string | null) => void;
  /** the question whose Possible answers are open (M12) */
  answersFor: string | null;
  onAnswers: (id: string | null) => void;
}) {
  const [kind, setKind] = useState<"all" | ItemKind>("all");
  const [pathId, setPathId] = useState("");
  const [sel, setSel] = useState<string[]>([]);
  const [testing, setTesting] = useState<string[] | null>(null);
  const [extending, setExtending] = useState<string | null>(null);
  const [recording, setRecording] = useState<FindingTarget | null>(null);
  const talks = useDiscussions({ kind: "question" }).data?.discussions ?? [];
  const q = useQuery({
    queryKey: ["bank", "board", kind, pathId, paperId],
    queryFn: () => bank.list({ kind: kind === "all" ? undefined : kind, path_id: pathId || undefined, paper_id: paperId ?? undefined }),
  });
  const items = q.data?.items ?? [];
  const open = items.find((i) => i.id === openItem) ?? null;
  const toggle = (id: string) => setSel((xs) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]));
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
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
      {creating && <NewItemForm paths={q.data?.all_paths ?? []} onDone={onCreated} />}
      <QueryState pending={q.isPending} error={q.error}>
        <div className="grid items-start gap-2.5 md:grid-cols-2 xl:grid-cols-4" data-testid="board">
          {COLUMNS.map((c) => {
            const its = items.filter((i) => c.stages.includes(i.stage));
            return (
              <section key={c.id} aria-label={c.label} className="flex min-w-0 flex-col gap-2 rounded-[var(--radius-card)] bg-surface-2 p-2" data-testid={`column-${c.id}`}>
                <h3 className="label flex items-center gap-1.5 px-1">
                  {c.label} <span className="rounded-full bg-surface px-1.5 text-[11px]">{its.length}</span>
                </h3>
                {its.length ? its.map((i) => <BoardCard key={i.id} item={i} selected={sel.includes(i.id)} hot={answersFor === i.id} onToggle={() => toggle(i.id)} onOpen={() => onOpenItem(i.id)} onAnswers={() => onAnswers(i.id)} />) : <p className="m-0 px-1 text-[12.5px] text-muted">{c.empty}</p>}
              </section>
            );
          })}
        </div>
      </QueryState>
      {sel.length > 0 && (
        <div className="sticky bottom-3 z-10 flex flex-wrap items-center gap-2 self-center rounded-[var(--radius-card)] border border-line bg-surface px-3 py-2 shadow-[var(--shadow)]" data-testid="selection-bar">
          <span className="text-[13px] font-medium">{sel.length} selected</span>
          <Button size="sm" variant="primary" onClick={() => setTesting(sel)} data-testid="test-selected">
            Test in an experiment
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSel([])}>
            Clear
          </Button>
        </div>
      )}
      <Drawer open={open !== null} onOpenChange={(v) => !v && onOpenItem(null)} title={open?.kind === "experiment" ? "Experiment idea" : "Question"}>
        {open && (
          <ItemCard
            item={open}
            talks={talks.filter((t) => t.item_id === open.id)}
            onExtend={() => setExtending(open.id)}
            onTest={() => setTesting([open.id])}
            onRecord={() => setRecording({ candidates: [open], itemIds: [open.id] })}
          />
        )}
      </Drawer>
      <StartExperimentDrawer
        open={testing !== null}
        itemIds={testing}
        onClose={() => {
          setTesting(null);
          setSel([]);
        }}
      />
      <ExtendQuestionDrawer itemId={extending} onClose={() => setExtending(null)} />
      <FindingDrawer target={recording} onClose={() => setRecording(null)} />
      <AnswersDrawer itemId={answersFor} onClose={() => onAnswers(null)} />
    </div>
  );
}

function BoardCard({ item, selected, hot, onToggle, onOpen, onAnswers }: { item: ResearchItem; selected: boolean; hot: boolean; onToggle: () => void; onOpen: () => void; onAnswers: () => void }) {
  const navigate = useNavigate();
  const last = item.findings[item.findings.length - 1];
  return (
    <article className={cn("card flex flex-col gap-1.5 !p-2.5 text-[13px]", (selected || hot) && "outline outline-2 -outline-offset-1 outline-accent")} data-testid="board-card" data-stage={item.stage}>
      <div className="flex items-start gap-2">
        {item.stage !== "dropped" && <input type="checkbox" aria-label={`Select: ${item.text}`} className="mt-[3px]" checked={selected} onChange={onToggle} />}
        <button type="button" className="min-w-0 flex-1 text-left hover:text-accent" onClick={onOpen} data-testid="board-open">
          {item.text}
        </button>
      </div>
      {item.quote && item.quote !== item.text && <p className="quote-line m-0 line-clamp-2 text-[12.5px]">“{item.quote}”</p>}
      {item.raised_by && <RaisedBy r={item.raised_by} />}
      <span className="flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted">
        <Pill tone={item.kind === "experiment" ? "warn" : "acc"}>{item.kind === "experiment" ? "experiment idea" : "question"}</Pill>
        {item.source?.paper_title ? <span>{item.source.paper_title.split(":")[0]}</span> : null}
        {item.source?.label ? <span>· {item.source.label}</span> : !item.source ? <span>Written by you</span> : null}
      </span>
      {item.stage === "exploring" && item.child && (
        <span className="text-[12px] text-muted" data-testid="board-child">
          Path:{" "}
          <Link to="/paths/$pathId" params={{ pathId: item.child.id }} className="text-accent hover:underline">
            {item.child.title || "Building…"}
          </Link>
        </span>
      )}
      {last && (
        <div className="flex flex-col gap-0.5 border-l-[3px] border-line pl-2">
          <VerdictPill f={last} />
          <span className="line-clamp-3">{last.body}</span>
        </div>
      )}
      {item.stage === "answered" && !item.findings.some((f) => f.answers) && <span className="text-[12px] text-muted">answered (no finding)</span>}
      {item.stage !== "dropped" && <AnswersLine item={item} onOpen={onAnswers} />}
      {item.experiments.length > 0 && (
        <span className="text-[12px] text-muted">
          Tested in{" "}
          {item.experiments.map((e, k) => (
            <span key={e.id}>
              {k > 0 && ", "}
              <button type="button" className="text-accent hover:underline" onClick={() => void navigate({ to: "/journal/$expId", params: { expId: e.id } })}>
                {e.title}
              </button>
            </span>
          ))}
        </span>
      )}
    </article>
  );
}
