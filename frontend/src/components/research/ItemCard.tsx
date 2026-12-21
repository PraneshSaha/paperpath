/** One question or experiment idea in full (docs/phases/M7.md §7.4, M11): where it came from, its papers, the
 * path built toward it, the experiments testing it, your findings, notes and discussions; and the New question
 * form. Shown from the Research Board. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { DiscussDrawer } from "../discussion/DiscussDrawer";
import type { DiscussionRow } from "../../lib/discussions";
import { PaperSearch } from "../PaperSearch";
import { useToast } from "../toast";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Card } from "../ui/card";
import { ErrorText, Field } from "../ui/field";
import { Pill } from "../ui/pill";
import { bank, type ItemKind, type ItemList, type ItemStage, type ItemStatus, type ResearchItem } from "../../lib/passes";
import { FindingList } from "./Findings";

const STATUSES: ItemStatus[] = ["open", "answered", "dropped"];
export const STAGE_LABEL: Record<ItemStage, string> = { open: "open", exploring: "exploring", testing: "testing", answered: "answered", dropped: "dropped" };
const short = (t: string) => t.split(":")[0];

export function useBankRefresh() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: ["bank"] });
}

export function NewItemForm({ paths, onDone }: { paths: ItemList["paths"]; onDone: () => void }) {
  const refresh = useBankRefresh();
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

export function ItemCard({ item, talks, onExtend, onTest, onRecord }: { item: ResearchItem; talks: DiscussionRow[]; onExtend: () => void; onTest: () => void; onRecord: () => void }) {
  const refresh = useBankRefresh();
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
        <span className="ml-auto flex shrink-0 items-center gap-2">
          <span className="text-xs text-muted" data-testid="item-stage">
            {STAGE_LABEL[item.stage]}
          </span>
          <select aria-label="Your mark" title="Your own mark: answered by reading, or dropped. Testing and exploring follow from experiments and paths." value={item.status} onChange={(e) => update.mutate({ status: e.target.value as ItemStatus })} className="!w-auto" data-testid="item-status">
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </span>
      </div>
      <p className="m-0 text-[14.5px]">{item.text}</p>
      {item.raised_by && <RaisedBy r={item.raised_by} />}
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
        <Button size="sm" onClick={onTest} data-testid="item-start">
          Test in an experiment
        </Button>
        <Button size="sm" onClick={onRecord} data-testid="item-record">
          Record finding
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
      {item.experiments.length > 0 && (
        <span className="flex flex-wrap items-baseline gap-x-2 text-[13px] text-muted" data-testid="item-experiments">
          Tested in:
          {item.experiments.map((e) => (
            <Link key={e.id} to="/journal/$expId" params={{ expId: e.id }} className="text-accent hover:underline" data-testid="item-experiment">
              {e.title}
            </Link>
          ))}
        </span>
      )}
      <FindingList list={item.findings} />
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

/** Where a question came from when a finding raised it (M11-3). */
export function RaisedBy({ r }: { r: NonNullable<ResearchItem["raised_by"]> }) {
  return (
    <span className="text-[12.5px] text-muted" data-testid="raised-by">
      Raised by a finding ({r.verdict}) on{" "}
      <Link to="/research" search={{ item: r.item.id }} className="text-accent hover:underline">
        “{r.item.text.length > 90 ? `${r.item.text.slice(0, 90)}…` : r.item.text}”
      </Link>
    </span>
  );
}
