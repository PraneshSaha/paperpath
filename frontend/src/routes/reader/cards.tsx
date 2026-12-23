import { Link } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, HelpCircle, MessageSquarePlus, Sparkles, MessagesSquare, Layers, Trash2 } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Kbd, TagSwatch } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Label } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { MenuItem, MenuList } from "../../components/ui/menu";
import { Popover, type Anchor } from "../../components/ui/popover";
import { Toolbar } from "../../components/ui/toolbar";
import { useToast } from "../../components/toast";
import { review } from "../../lib/learn";
import { authorsLine, lib, reader, type Annotation, type BibEntry, type HighlightTag } from "../../lib/library";
import { tagColor } from "./overlays";

const ICON = { size: 15, strokeWidth: 1.6 } as const;

/** Tag swatches as buttons; digit keys are the shortcuts. */
export function TagPicker({ tags, value, onPick }: { tags: HighlightTag[]; value: string | null; onPick: (t: HighlightTag) => void }) {
  return (
    <div role="group" aria-label="Highlight colour" className="flex flex-wrap items-center gap-1">
      {tags.map((t, i) => (
        <button
          key={t.id}
          type="button"
          title={`${t.name} (${i + 1})`}
          aria-label={`Highlight: ${t.name}`}
          aria-pressed={value === t.id}
          onClick={() => onPick(t)}
          className="inline-flex h-[var(--h-control-sm)] items-center gap-1 rounded-md px-1.5 text-[12px] hover:bg-surface-2 aria-pressed:bg-surface-2"
        >
          <TagSwatch color={t.color} on={value === t.id} size={14} />
          <span className="text-muted">{i + 1}</span>
        </button>
      ))}
    </div>
  );
}

/** Before a thread starts: your own question about the passage or area, optional. Enter asks (empty: about
 *  the passage as it is), Shift+Enter is a new line, Esc goes back. */
export function AskCompose({ quote, onAsk, onBack }: { quote?: string; onAsk: (question: string) => void; onBack: () => void }) {
  const [q, setQ] = useState("");
  const back = useRef(onBack);
  back.current = onBack;
  useEffect(() => {
    // before the popover's own Esc (which closes it): back to the actions instead
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        back.current();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);
  return (
    <div className="flex flex-col gap-2 p-1" data-testid="ask-compose">
      {quote && <blockquote className="line-clamp-2 border-l-[3px] border-accent pl-2 font-paper text-[13px] italic text-muted">“{quote}”</blockquote>}
      <textarea
        aria-label="Your question"
        autoFocus
        rows={3}
        value={q}
        maxLength={4000}
        placeholder="Your question (optional)"
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            onAsk(q.trim());
          }
        }}
        className="w-full"
      />
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-auto text-[11.5px] text-muted">Enter to ask · Esc to go back</span>
        <Button size="sm" variant="ghost" onClick={onBack}>
          Back
        </Button>
        <Button size="sm" variant="primary" onClick={() => onAsk(q.trim())}>
          <MessagesSquare {...ICON} /> Ask
        </Button>
      </div>
    </div>
  );
}

/** What you can do with selected text. Later-milestone actions are visible but disabled. */
export function SelectionMenu({
  anchor,
  tags,
  tag,
  text,
  busy,
  error,
  onHighlight,
  onNote,
  onExplain,
  onAsk,
  composing,
  onCompose,
  questionForm,
  onQuestion,
  onReview,
  aiReason,
  questionsHere = 0,
  onQuestionsHere,
  onClose,
}: {
  anchor: Anchor;
  tags: HighlightTag[];
  tag: string;
  text: string;
  busy: boolean;
  error: unknown;
  onHighlight: (t: HighlightTag) => void;
  onNote: () => void;
  onExplain: () => void;
  onAsk: (question: string) => void;
  composing: boolean;
  onCompose: (on: boolean) => void;
  /** Note a question: the open form (it replaces the actions), or null. */
  questionForm: ReactNode;
  onQuestion: () => void;
  onReview: () => void;
  aiReason?: string;
  /** M13: questions already noted from the selected passage (0: none, or marks hidden) */
  questionsHere?: number;
  onQuestionsHere?: () => void;
  onClose: () => void;
}) {
  return (
    <Popover anchor={anchor} onClose={onClose} label="Selection" width={composing || questionForm ? 320 : 260} autoFocus={false} className="gap-1.5 p-1.5">
      {questionForm ? (
        <div className="p-1">{questionForm}</div>
      ) : composing ? (
        <AskCompose quote={text} onAsk={onAsk} onBack={() => onCompose(false)} />
      ) : (
        <>
      <TagPicker tags={tags} value={tag} onPick={onHighlight} />
      <MenuList label="Selection actions">
        {questionsHere > 0 && onQuestionsHere && (
          <MenuItem icon={<HelpCircle {...ICON} className="text-[var(--pp-q-ui)]" />} onSelect={onQuestionsHere}>
            <span className="font-medium text-[var(--pp-q-ui)]">
              {questionsHere} question{questionsHere === 1 ? "" : "s"} here
            </span>
          </MenuItem>
        )}
        <MenuItem icon={<TagSwatch color={tags.find((t) => t.id === tag)?.color ?? "#f5d547"} />} onSelect={() => onHighlight(tags.find((t) => t.id === tag) ?? tags[0])} disabled={busy} hint={<Kbd>h</Kbd>}>
          Highlight
        </MenuItem>
        <MenuItem icon={<MessageSquarePlus {...ICON} />} onSelect={onNote} disabled={busy} hint={<Kbd>n</Kbd>}>
          Note
        </MenuItem>
        <MenuItem
          icon={<Copy {...ICON} />}
          onSelect={() => {
            void navigator.clipboard?.writeText(text);
            onClose();
          }}
        >
          Copy
        </MenuItem>
        <MenuItem icon={<Sparkles {...ICON} />} onSelect={onExplain} disabled={Boolean(aiReason)} title={aiReason} hint={<Kbd>e</Kbd>}>
          Explain
        </MenuItem>
        <MenuItem icon={<MessagesSquare {...ICON} />} onSelect={() => onCompose(true)} disabled={Boolean(aiReason)} title={aiReason} hint={<Kbd>t</Kbd>}>
          Ask in thread
        </MenuItem>
        <MenuItem icon={<HelpCircle {...ICON} />} onSelect={onQuestion} hint={<Kbd>q</Kbd>} title="Save a question or experiment idea about this passage to your Research board">
          Note a question
        </MenuItem>
        <MenuItem icon={<Layers {...ICON} />} onSelect={onReview} disabled={busy} title="Highlight it and make a review card: the quote on the front, your note or the thread's answer on the back">
          Add to review
        </MenuItem>
      </MenuList>
      {aiReason && <SetupAI />}
      <ErrorText error={error} />
        </>
      )}
    </Popover>
  );
}

/** Shown where Ask is disabled because no AI provider is set up. */
export function SetupAI() {
  return (
    <p className="px-2 text-[12px] text-muted">
      To explain or ask,{" "}
      <Link to="/preferences/providers" className="text-accent hover:underline">
        set up an AI provider in Preferences
      </Link>
      .
    </p>
  );
}

/** An existing highlight, note or area: change its tag, edit the note, delete it. */
export function AnnotationCard({
  anchor,
  ann,
  fileId,
  tags,
  startEditing,
  onClose,
  onChanged,
  onAskArea,
  areaAskReason,
}: {
  anchor: Anchor;
  ann: Annotation;
  fileId: number;
  tags: HighlightTag[];
  startEditing?: boolean;
  onClose: () => void;
  onChanged: () => void;
  /** Explain / ask about an area crop (needs a model that can read images). */
  onAskArea?: (mode: "popover" | "thread", question?: string) => void;
  areaAskReason?: string;
}) {
  const [composing, setComposing] = useState(false);
  const [note, setNote] = useState(ann.note_md ?? "");
  const [editing, setEditing] = useState(Boolean(startEditing || ann.note_md));
  const [confirm, setConfirm] = useState(false);
  const update = useMutation({
    mutationFn: (body: { tag?: string; color?: string; note_md?: string | null }) => reader.update(fileId, ann.id, body),
    onSuccess: onChanged,
  });
  const remove = useMutation({ mutationFn: () => reader.remove(fileId, ann.id), onSuccess: () => (onChanged(), onClose()) });
  const dirty = note !== (ann.note_md ?? "");
  const toast = useToast((s) => s.show);
  const addReview = useMutation({
    mutationFn: () => review.add(ann.id),
    onSuccess: (r) => toast(r.created ? "Added to review" : "Already in review"),
  });
  return (
    <Popover anchor={anchor} onClose={onClose} label={ann.kind === "area" ? "Area" : "Highlight"} width={320}>
      <TagPicker tags={tags} value={ann.tag} onPick={(t) => update.mutate({ tag: t.id, color: t.color })} />
      {ann.kind === "area" && ann.has_image && (
        <img src={reader.imageUrl(fileId, ann.id, ann.updated_at)} alt="Selected area" className="max-h-40 self-start rounded border border-line" />
      )}
      {ann.quote && (
        <blockquote className="line-clamp-4 border-l-[3px] pl-2 font-paper text-[13.5px]" style={{ borderColor: tagColor(ann, tags) }}>
          {ann.quote}
        </blockquote>
      )}
      {composing && onAskArea ? (
        <AskCompose onAsk={(q) => onAskArea("thread", q)} onBack={() => setComposing(false)} />
      ) : (
        <>
      {editing ? (
        <textarea
          aria-label="Note"
          value={note}
          data-autofocus={startEditing ? "" : undefined}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && dirty) update.mutate({ note_md: note.trim() || null });
          }}
          rows={4}
          placeholder="Your note (Markdown is fine)"
          className="w-full"
        />
      ) : null}
      <Toolbar>
        {editing ? (
          <Button size="sm" variant="primary" disabled={!dirty || update.isPending} onClick={() => update.mutate({ note_md: note.trim() || null })}>
            Save note
          </Button>
        ) : (
          <Button size="sm" onClick={() => setEditing(true)}>
            <MessageSquarePlus {...ICON} /> Add note
          </Button>
        )}
        {ann.kind === "area" && ann.has_image && onAskArea && (
          <>
            <Button size="sm" variant="ghost" onClick={() => onAskArea("popover")} disabled={Boolean(areaAskReason)} title={areaAskReason}>
              <Sparkles {...ICON} /> Explain
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setComposing(true)} disabled={Boolean(areaAskReason)} title={areaAskReason}>
              <MessagesSquare {...ICON} /> Ask
            </Button>
          </>
        )}
        {ann.quote && (
          <Button size="sm" variant="ghost" onClick={() => addReview.mutate()} disabled={addReview.isPending} title="Make a review card from this highlight">
            <Layers {...ICON} /> Review
          </Button>
        )}
        <span className="flex-1" />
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
          <Button size="sm" variant="ghost" aria-label="Delete highlight" onClick={() => setConfirm(true)}>
            <Trash2 {...ICON} />
          </Button>
        )}
      </Toolbar>
        </>
      )}
      {update.isSuccess && !dirty && <span className="text-xs text-muted">Saved</span>}
      <ErrorText error={update.error || remove.error || addReview.error} />
    </Popover>
  );
}

/** What a citation points to: the reference, its paper if we know it, and what you can do next. */
export function CitationCard({
  anchor,
  entries,
  fileId,
  autoFocus,
  onClose,
  onHover,
  onGoTo,
  onResolved,
  onAskRelates,
  aiReason,
}: {
  anchor: Anchor;
  entries: BibEntry[];
  fileId: number;
  autoFocus: boolean;
  onClose: () => void;
  onHover: (inside: boolean) => void;
  onGoTo: (e: BibEntry) => void;
  onResolved: () => void;
  onAskRelates: (e: BibEntry) => void;
  aiReason?: string;
}) {
  return (
    <Popover anchor={anchor} onClose={onClose} label="Citation" width={380} autoFocus={autoFocus} className="p-0">
      <div className="flex max-h-[60vh] flex-col overflow-y-auto" onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)}>
        {entries.map((e, i) => (
          <Entry key={e.id} e={e} fileId={fileId} first={i === 0} onGoTo={onGoTo} onResolved={onResolved} onAskRelates={onAskRelates} aiReason={aiReason} />
        ))}
      </div>
    </Popover>
  );
}

function Entry({
  e,
  fileId,
  first,
  onGoTo,
  onResolved,
  onAskRelates,
  aiReason,
}: {
  e: BibEntry;
  fileId: number;
  first: boolean;
  onGoTo: (e: BibEntry) => void;
  onResolved: () => void;
  onAskRelates: (e: BibEntry) => void;
  aiReason?: string;
}) {
  const qc = useQueryClient();
  const resolve = useMutation({ mutationFn: () => reader.resolve(fileId, e.id), onSuccess: onResolved });
  const fetchPdf = useMutation({
    mutationFn: (paper_id: number) => lib.fetch({ paper_id }),
    onSuccess: () => {
      onResolved();
      void qc.invalidateQueries({ queryKey: ["library"] });
    },
  });
  const p = e.paper ?? resolve.data?.paper ?? null;
  const notFound = resolve.isSuccess && !resolve.data?.paper;
  return (
    <div className={`flex flex-col gap-2 p-3 ${first ? "" : "border-t border-line"}`}>
      <div className="flex items-baseline gap-2">
        {e.marker && <Label>{e.marker}</Label>}
        <div className="min-w-0 font-paper text-[14.5px] font-semibold">{p?.title ?? (e.title_guess || e.raw.slice(0, 140))}</div>
      </div>
      {p ? (
        <>
          <div className="text-xs text-muted">
            {[authorsLine(p.authors), p.venue, p.year, p.citation_count != null ? `${p.citation_count.toLocaleString()} citations` : null].filter(Boolean).join(" · ")}
          </div>
          {(p.tldr || p.abstract) && <p className="line-clamp-4 text-[13px]">{p.tldr ?? p.abstract}</p>}
        </>
      ) : (
        <p className="line-clamp-3 text-[12.5px] text-muted">{e.raw}</p>
      )}
      {notFound && <p className="text-xs text-muted">No match found online for this reference.</p>}
      <Toolbar>
        {p?.has_file ? (
          <Button size="sm" variant="primary" asChild>
            <Link to="/read/$paperId" params={{ paperId: String(p.id) }}>
              Open
            </Link>
          </Button>
        ) : p ? (
          <Button size="sm" variant="primary" onClick={() => fetchPdf.mutate(p.id)} disabled={fetchPdf.isPending || fetchPdf.isSuccess || !p.open_access}>
            {fetchPdf.isSuccess ? "Downloading…" : p.open_access ? "Get PDF" : "No open PDF"}
          </Button>
        ) : (
          <Button size="sm" onClick={() => resolve.mutate()} disabled={resolve.isPending || notFound}>
            {resolve.isPending ? "Looking up…" : "Look it up"}
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => onGoTo(e)}>
          Go to reference
        </Button>
        <Button size="sm" variant="ghost" disabled title="Coming in M3">
          Add to path <span className="text-[11px] text-muted">M3</span>
        </Button>
        <Button size="sm" variant="ghost" onClick={() => onAskRelates(e)} disabled={Boolean(aiReason)} title={aiReason}>
          <MessagesSquare {...ICON} /> Ask how it relates
        </Button>
      </Toolbar>
      <ErrorText error={resolve.error || fetchPdf.error} />
    </div>
  );
}
