/** Paths built onward from what you've read (docs/phases/M8.md): the read-papers checklist, the
 * "Build a path toward this question" drawer, the path page's question picker, and the draft's
 * "Built on N papers you've read" list with Add back. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { onward, shortTitle, type ReadPaper } from "../../lib/onward";
import { bank } from "../../lib/passes";
import { paths, type Depth, type Path } from "../../lib/paths";
import { useToast } from "../toast";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Card } from "../ui/card";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Pill } from "../ui/pill";
import { QueryState } from "../ui/state";
import { Toolbar } from "../ui/toolbar";

/** The depth choice every new-path form uses. */
export function DepthField({ value, onChange }: { value: Depth; onChange: (d: Depth) => void }) {
  return (
    <Field label="Depth">
      <Segmented
        label="Depth"
        value={value}
        onChange={onChange}
        options={[
          { value: "overview", label: "Quick · ~5" },
          { value: "standard", label: "Standard · ~12" },
          { value: "deep", label: "Deep · 20+" },
        ]}
      />
    </Field>
  );
}

/** Papers with a tick each (all ticked to start); `off` holds the unticked ones. */
export function ReadChecks({ label, papers, off, setOff, hint, testid }: { label: string; papers: ReadPaper[]; off: Set<number>; setOff: (s: Set<number>) => void; hint?: string; testid: string }) {
  const toggle = (id: number) => {
    const s = new Set(off);
    if (s.has(id)) s.delete(id);
    else s.add(id);
    setOff(s);
  };
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <span className="text-[12.5px] font-medium">
        {label} ({papers.length - papers.filter((p) => off.has(p.paper_id)).length}
        {off.size ? ` of ${papers.length}` : ""})
      </span>
      {papers.length ? (
        <ul aria-label={label} data-testid={testid} className="m-0 flex max-h-[240px] list-none flex-col gap-1 overflow-y-auto rounded-[var(--radius-control)] border border-line p-2">
          {papers.map((p) => (
            <li key={p.paper_id}>
              <label className="flex items-start gap-2 text-[13px]">
                <input type="checkbox" className="mt-[3px]" checked={!off.has(p.paper_id)} onChange={() => toggle(p.paper_id)} />
                <span className="min-w-0">
                  <span className="font-paper">{shortTitle(p.title)}</span> <span className="text-muted">{p.year ?? ""}</span>
                  <span className="block text-xs text-muted">{p.why}</span>
                </span>
              </label>
            </li>
          ))}
        </ul>
      ) : (
        <span className="text-xs text-muted">None yet.</span>
      )}
      {hint && papers.length > 0 && <span className="text-xs text-muted">{hint}</span>}
    </div>
  );
}

/** Open the path a build just started, and refresh what lists it. */
function useOpenBuilt() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  return (id: string, msg: string) => {
    void qc.invalidateQueries({ queryKey: ["paths"] });
    void qc.invalidateQueries({ queryKey: ["bank"] });
    toast(msg);
    void navigate({ to: "/paths/$pathId", params: { pathId: id } });
  };
}

/** "Build a path toward this question": onward from a path you've read, or from the question alone. */
export function ExtendQuestionDrawer({ itemId, onClose }: { itemId: string | null; onClose: () => void }) {
  return (
    <Drawer open={itemId !== null} onOpenChange={(v) => !v && onClose()} title="Build a path toward this question">
      {itemId && <ExtendQuestionBody key={itemId} itemId={itemId} onClose={onClose} />}
    </Drawer>
  );
}

function ExtendQuestionBody({ itemId, onClose }: { itemId: string; onClose: () => void }) {
  const [parent, setParent] = useState<string | undefined>(undefined); // undefined: the default; "": none
  const [off, setOff] = useState<Set<number>>(new Set());
  const [depth, setDepth] = useState<Depth>("standard");
  const pre = useQuery({ queryKey: ["onward", "question", itemId, parent ?? null], queryFn: () => onward.questionPreview(itemId, parent) });
  const opened = useOpenBuilt();
  const d = pre.data;
  const build = useMutation({
    mutationFn: () => onward.extend(itemId, { path_id: d?.parent_id ?? null, known_ids: (d?.known ?? []).map((k) => k.paper_id).filter((k) => !off.has(k)), depth }),
    onSuccess: (r) => (onClose(), opened(r.id, d?.item.status === "open" ? "Building the path. The question is now exploring" : "Building the path")),
  });
  const kind = d?.item.kind === "experiment" ? "idea" : "question";
  return (
    <QueryState pending={pre.isPending} error={pre.error}>
      {d && (
        <div className="flex flex-col gap-4" data-testid="extend-question">
          <p className="quote-line m-0">{d.item.text}</p>
          {d.child ? (
            <Callout tone="info">
              There's already a path for this {kind}:{" "}
              <Link to="/paths/$pathId" params={{ pathId: d.child.id }} className="text-accent hover:underline" onClick={onClose}>
                {d.child.title}
              </Link>
              .
            </Callout>
          ) : (
            <>
              <Field
                label="Build onward from"
                htmlFor="onward-from"
                hint={d.parent_id ? "The new path is linked to this one and starts where your reading of it ends." : `No parent path. The papers linked to the ${kind} count as read.`}
              >
                <select id="onward-from" value={d.parent_id ?? ""} onChange={(e) => (setParent(e.target.value), setOff(new Set()))}>
                  {d.parents.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title}
                    </option>
                  ))}
                  <option value="">None: start from my {kind}</option>
                </select>
              </Field>
              <ReadChecks
                label="Papers you've read"
                papers={d.known}
                off={off}
                setOff={setOff}
                testid="onward-known"
                hint="These aren't put on the new path again; it builds on them and its notes may refer to them. Untick one to let it be picked again."
              />
              <DepthField value={depth} onChange={setDepth} />
              {d.item.status === "open" && (
                <Callout tone="info">
                  The {kind} moves from <b>open</b> to <b>exploring</b> and links to the new path.
                </Callout>
              )}
              <Toolbar end>
                <Button variant="ghost" onClick={onClose}>
                  Cancel
                </Button>
                <Button variant="primary" onClick={() => build.mutate()} disabled={build.isPending} data-testid="onward-build">
                  {build.isPending ? "Starting…" : "Build path"}
                </Button>
              </Toolbar>
              <ErrorText error={build.error} />
            </>
          )}
        </div>
      )}
    </QueryState>
  );
}

/** The path page's "Toward one of your questions…": this path's open questions, pick one. */
export function TowardQuestionDrawer({ p, open, onOpenChange }: { p: Path; open: boolean; onOpenChange: (v: boolean) => void }) {
  const [item, setItem] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["bank", "path", p.id], queryFn: () => bank.list({ path_id: p.id }), enabled: open });
  const items = (q.data?.items ?? []).filter((i) => i.stage !== "answered" && i.stage !== "dropped" && !i.child);
  return (
    <>
      <Drawer open={open && item === null} onOpenChange={onOpenChange} title="Toward one of your questions" description="Open questions and experiment ideas from this path. Pick one to build the next path toward it.">
        <QueryState pending={q.isPending} error={q.error}>
          <div className="flex flex-col gap-2.5" data-testid="toward-list">
            {items.length ? (
              items.map((i) => (
                <Card key={i.id} className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Pill tone={i.kind === "experiment" ? "warn" : "acc"}>{i.kind === "experiment" ? "experiment idea" : "question"}</Pill>
                    {i.source?.label && <span className="text-xs text-muted">{i.source.label}</span>}
                  </div>
                  <p className="m-0 text-[14px]">{i.text}</p>
                  <Toolbar end>
                    <Button size="sm" onClick={() => setItem(i.id)}>
                      Choose
                    </Button>
                  </Toolbar>
                </Card>
              ))
            ) : (
              <Card>
                <p className="m-0 text-muted">
                  No open questions on this path. Send lines from your passes to{" "}
                  <Link to="/research" className="text-accent hover:underline">
                    your Research board
                  </Link>
                  , or write one there.
                </p>
              </Card>
            )}
          </div>
        </QueryState>
      </Drawer>
      <ExtendQuestionDrawer itemId={item} onClose={() => (setItem(null), onOpenChange(false))} />
    </>
  );
}

/** "Built on N papers you've read": what this path doesn't repeat; a draft can add any back. */
export function BuiltOn({ p }: { p: Path }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [open, setOpen] = useState(p.status === "draft");
  const add = useMutation({
    mutationFn: (paperId: number) => paths.add(p.id, { paper_id: paperId }),
    onSuccess: () => (void qc.invalidateQueries({ queryKey: ["path", p.id] }), toast("Added back to this draft")),
  });
  if (!p.known.length) return null;
  const draft = p.status === "draft";
  return (
    <Card className="flex flex-col gap-2" data-testid="built-on">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex flex-wrap items-baseline gap-x-2">
          <b>
            Built on {p.known.length} paper{p.known.length === 1 ? "" : "s"} you've read
          </b>
          <span className="text-[13px] text-muted">They aren't on this path again; the notes build on them.</span>
        </span>
        <Button size="sm" variant="ghost" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          {open ? "Hide" : "Show them"}
        </Button>
      </div>
      {open && (
        <>
          <ul className="m-0 flex list-none flex-col p-0">
            {p.known.map((k) => (
              <li key={k.paper_id} className="flex flex-wrap items-center justify-between gap-2 border-b border-line py-1.5 text-[13px] last:border-b-0">
                <span className="min-w-0">
                  <span className="font-paper">{shortTitle(k.title)}</span>{" "}
                  <span className="text-muted">
                    {k.year ?? ""} · {k.why}
                  </span>
                </span>
                {k.on_path ? (
                  <Pill tone="acc">on this path</Pill>
                ) : draft ? (
                  <Button size="sm" onClick={() => add.mutate(k.paper_id)} disabled={add.isPending} data-testid="add-back">
                    Add back
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
          {draft && <span className="text-xs text-muted">Add back puts the paper on this draft. Your quiz result comes with it, and you can retest.</span>}
          <ErrorText error={add.error} />
        </>
      )}
    </Card>
  );
}
