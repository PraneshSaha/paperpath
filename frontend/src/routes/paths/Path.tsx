import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { useConceptCard } from "../../components/path/ConceptDrawer";
import { Carried, ScoreRows } from "../../components/path/bits";
import { ExpandDrawer, expandedCount } from "../../components/path/Expand";
import { PaperTable } from "../../components/path/PaperTable";
import { useToast } from "../../components/toast";
import { PickList, Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader, Label } from "../../components/ui/card";
import { Drawer } from "../../components/ui/drawer";
import { ErrorText, Field } from "../../components/ui/field";
import { BuiltOn, TowardQuestionDrawer } from "../../components/path/Onward";
import { Menu, MenuItem } from "../../components/ui/menu";
import { BusyPill, Pill, type Tone } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { post } from "../../lib/api";
import { DEPTH_LABEL, IMPL_LABEL, fmtK, paths, statusLabel, totalScore, useBuilderGate, usePath, type Impl, type Path, type PathNode, type Regen } from "../../lib/paths";
import { NODE_STATUS_LABEL, nodeTone, quiz as quizApi } from "../../lib/learn";
import { PathExperiments } from "../../components/path/PathExperiments";
import { openProblems, type ExtendKind } from "../../lib/openProblems";
import { BuildProgress } from "./NewPath";
import { CitationGraph, ConceptMap, SpineGraph } from "./graphs/Graphs";
import { ComparisonView } from "./Comparison";
import { PassDots, PrimaryControl, primaryNote, useAcceptAll } from "../../components/path/Primary";

type View = "path" | "cite" | "concept" | "list" | "dims";
const IMPL_TONE: Record<Impl, Tone> = { full: "good", partial: "warn", theory: "neutral" };

/** A draft edit: run it, refresh the path and the list, confirm with a toast. */
function useEdit<A>(id: string, fn: (a: A) => Promise<unknown>, done?: string) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["path", id] });
      void qc.invalidateQueries({ queryKey: ["paths"] });
      if (done) toast(done);
    },
  });
}

export function PathPage() {
  const { pathId } = useParams({ from: "/paths/$pathId" });
  const { node } = useSearch({ from: "/paths/$pathId" });
  const q = usePath(pathId);
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {q.data && <PathView key={`${q.data.id}:${node ?? ""}`} p={q.data} initialNode={node} />}
    </QueryState>
  );
}

function PathView({ p, initialNode }: { p: Path; initialNode?: string }) {
  const navigate = useNavigate();
  const [view, setView] = useState<View>("path");
  const [sel, setSel] = useState<string | null>(() => (initialNode && p.nodes.some((n) => n.id === initialNode) ? initialNode : null));
  const [expandFrom, setExpandFrom] = useState<PathNode | null>(null);
  const tableBox = useRef<HTMLDivElement>(null);
  const showList = () => {
    setView("list");
    const smooth = !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    requestAnimationFrame(() => tableBox.current?.scrollIntoView?.({ block: "start", behavior: smooth ? "smooth" : "auto" }));
  };
  const [adding, setAdding] = useState(false);
  const [rebuild, setRebuild] = useState(false);
  const openConcept = useConceptCard((s) => s.open);
  const draft = p.status === "draft";
  const built = p.nodes.length > 0 && (p.status === "draft" || p.status === "active");
  // keep a valid selection: the first open (or first) spine paper
  useEffect(() => {
    if (!p.nodes.length) return;
    if (!sel || !p.nodes.some((n) => n.id === sel)) setSel((p.nodes.find((n) => n.status === "reading") ?? p.nodes.find((n) => n.status === "available") ?? p.nodes.find((n) => n.spine) ?? p.nodes[0]).id);
  }, [p.nodes, sel]);
  const node = p.nodes.find((n) => n.id === sel) ?? null;
  const retryFresh = useEdit(p.id, () => paths.retry(p.id, true), "Rebuilding from scratch");
  const next = p.nodes.find((n) => n.status === "reading" && n.in_library) ?? p.nodes.find((n) => (n.status === "available" || n.status === "retake") && n.in_library);
  const impl = p.nodes.filter((n) => n.impl && n.impl !== "theory").length;
  // M16: the optional Reproduce goal, counted on its own (one per paper)
  const reproduced = new Set(p.nodes.filter((n) => n.reproduce?.status === "done").map((n) => n.paper_id)).size;
  const nPrimary = p.nodes.filter((n) => n.primary === "primary").length;
  const nSuggested = p.nodes.filter((n) => n.primary === "suggested").length;
  const acceptAll = useAcceptAll(p.id);

  return (
    <div className="wrap">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-xs text-muted">
            <Link to="/paths" className="text-accent hover:underline">
              Paths
            </Link>{" "}
            / {p.built_from} · {DEPTH_LABEL[p.depth] ?? p.depth} · {statusLabel(p.status, p.archived)}
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <h1>{p.title}</h1>
            <Pill tone={draft ? "warn" : p.status === "active" ? "acc" : p.status === "failed" ? "bad" : "neutral"}>{statusLabel(p.status, p.archived)}</Pill>
          </div>
          {built && (
            <span className="text-[13px] tabular-nums text-muted">
              {p.nodes.length} papers · {p.stages.length} stages · {p.nodes.filter((n) => n.spine).length} on the spine · {impl} implementable ·{" "}
              {p.source === "openalex" ? "OpenAlex" : "Semantic Scholar"}
              {p.model ? ` · ${p.model}` : ""}
              {nPrimary + nSuggested > 0 ? ` · ${nPrimary} primary${nSuggested ? ` · ${nSuggested} suggested` : ""}` : ""}
              {reproduced > 0 ? <span data-testid="path-reproduced"> · {reproduced} reproduced</span> : null}
            </span>
          )}
        </div>
        {built && (
          <Toolbar>
            {nSuggested > 0 && (
              <Button onClick={() => acceptAll.mutate()} disabled={acceptAll.isPending} title="Mark every paper PaperPath suggests as primary" data-testid="accept-all">
                Accept all suggestions ({nSuggested})
              </Button>
            )}
            {p.status === "active" && (
              <ExtendMenu
                p={p}
                onPaper={(n) => {
                  setSel(n.id);
                  setExpandFrom(n);
                }}
              />
            )}
            <Button onClick={() => setRebuild(true)}>Rebuild</Button>
            {draft && <Button onClick={() => setAdding(true)}>Add paper</Button>}
            {p.status === "active" && (
              <Button variant="primary" disabled={!next} title={next ? undefined : "No open paper has its PDF yet"} onClick={() => next && void navigate({ to: "/read/$paperId", params: { paperId: String(next.paper_id) }, search: { node: next.id } })}>
                Continue reading
              </Button>
            )}
          </Toolbar>
        )}
      </header>

      {rebuild && (
        <Callout tone="warn" title="Rebuild this path from scratch?">
          <div className="flex flex-col gap-2">
            <span>The topic is analysed again and every step re-runs with the model. Your edits to this draft are replaced.</span>
            <Toolbar>
              <Button variant="primary" size="sm" disabled={retryFresh.isPending} onClick={() => retryFresh.mutate(undefined, { onSuccess: () => setRebuild(false) })}>
                Rebuild
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setRebuild(false)}>
                Keep this one
              </Button>
            </Toolbar>
            <ErrorText error={retryFresh.error} />
          </div>
        </Callout>
      )}

      {!built && <BuildProgress id={p.id} onOpen={() => undefined} />}

      {(p.parent || p.expansion || p.children.length > 0 || p.parents.length > 0 || p.combined_into.length > 0 || p.question) && <Lineage p={p} />}
      {built && draft && <DraftBanner p={p} sel={node} />}
      {built && <BuiltOn p={p} />}
      {built && p.status === "active" && <RequirePass p={p} />}
      {built && !draft && <PathExperiments p={p} onShowList={showList} />}

      {built && (
        <>
          <Toolbar className="justify-between">
            <Segmented
              label="View"
              value={view}
              onChange={setView}
              options={[
                { value: "path", label: "Path" },
                { value: "cite", label: "Citation graph" },
                { value: "concept", label: "Concept map" },
                { value: "list", label: "List" },
                { value: "dims", label: "Dimensions" },
              ]}
            />
            <span className="text-xs text-muted">Click a node (or Tab to it and press Enter) for details</span>
          </Toolbar>
          <div className="path-layout">
            <div className="flex min-w-0 flex-col gap-4">
              {view === "dims" ? (
                <ComparisonView p={p} />
              ) : view === "list" ? (
                <div ref={tableBox} className="scroll-mt-4">
                  <PaperTable p={p} sel={sel} onSelect={setSel} />
                </div>
              ) : (
                <div className="graph-box">
                  {view === "path" && <SpineGraph path={p} sel={sel} onSelect={setSel} />}
                  {view === "cite" && <CitationGraph path={p} sel={sel} onSelect={setSel} />}
                  {view === "concept" && <ConceptMap path={p} sel={sel} onConcept={(id) => openConcept({ id })} />}
                </div>
              )}
              <Families p={p} />
              {p.status === "active" && <LastStage p={p} />}
              <WhyNot p={p} />
            </div>
            {node && <Detail p={p} n={node} onExpand={() => setExpandFrom(node)} />}
          </div>
        </>
      )}
      <AddPaper p={p} open={adding} onOpenChange={setAdding} />
      {p.status === "active" && <ExpandDrawer p={p} node={expandFrom} onClose={() => setExpandFrom(null)} />}
    </div>
  );
}

function DraftBanner({ p, sel }: { p: Path; sel: PathNode | null }) {
  const toast = useToast((s) => s.show);
  const qc = useQueryClient();
  const [stage, setStage] = useState(() => (sel ? sel.stage : 0));
  const regen = useMutation({
    mutationFn: () => paths.regenerate(p.id, stage),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["path", p.id] }), // the status line takes over
  });
  const busy = p.regen?.status === "queued" || p.regen?.status === "running";
  const fin = useMutation({
    mutationFn: () => paths.finalise(p.id),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["path", p.id] });
      void qc.invalidateQueries({ queryKey: ["paths"] });
      toast(r.downloads ? `Path finalised · downloading ${r.downloads} stage-1 PDF${r.downloads === 1 ? "" : "s"}` : "Path finalised");
    },
  });
  return (
    <Callout tone="warn">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span>
          <b>Draft.</b> Remove, add or move papers, or ask for a stage to be regenerated. Finalising downloads the stage-1 PDFs.
        </span>
        <Toolbar>
          <select aria-label="Stage to regenerate" value={stage} onChange={(e) => setStage(Number(e.target.value))} className="h-[var(--h-control-sm)] text-[12.5px]">
            {p.stages.map((s, i) => (
              <option key={i} value={i}>
                Stage {i + 1}: {s.title}
              </option>
            ))}
          </select>
          <Button size="sm" onClick={() => regen.mutate()} disabled={regen.isPending || busy}>
            Regenerate stage {stage + 1} with more depth
          </Button>
          <Button variant="primary" size="sm" onClick={() => fin.mutate()} disabled={fin.isPending}>
            Finalise path
          </Button>
        </Toolbar>
      </div>
      {p.regen && <RegenStatus pathId={p.id} r={p.regen} onToast={toast} />}
      <ErrorText error={regen.error ?? fin.error} />
    </Callout>
  );
}

/** Where a stage regeneration is: waiting (and behind what), its current step, or how it ended. */
function RegenStatus({ pathId, r, onToast }: { pathId: string; r: Regen; onToast: (m: string) => void }) {
  const qc = useQueryClient();
  const stop = useMutation({
    mutationFn: () => post(`/jobs/${encodeURIComponent(r.job_id)}/cancel`),
    onSuccess: () => {
      onToast("Stopping the regeneration");
      void qc.invalidateQueries({ queryKey: ["path", pathId] });
    },
  });
  const n = r.stage + 1;
  const stopBtn = (
    <Button size="sm" variant="ghost" onClick={() => stop.mutate()} disabled={stop.isPending}>
      Stop
    </Button>
  );
  return (
    <div data-testid="regen-status" data-status={r.status} className="mt-2 flex flex-wrap items-center gap-2 text-[13px]">
      {r.status === "queued" && (
        <>
          <Pill tone="warn">Stage {n} regeneration queued</Pill>
          <span className="text-muted">
            {r.waiting_for ? `Waiting for ${r.waiting_for} to finish: tasks run one at a time.` : "Starting shortly."}
          </span>
          {stopBtn}
        </>
      )}
      {r.status === "running" && (
        <>
          <BusyPill>
            Regenerating stage {n}
            {r.step ? `: ${r.step}` : "…"}
          </BusyPill>
          {stopBtn}
        </>
      )}
      {r.status === "succeeded" && (
        <Pill tone="good" wrap>
          {r.added.length ? `Stage ${n} regenerated · added ${r.added.join(", ")}` : `Stage ${n} regenerated · nothing new fit this stage`}
        </Pill>
      )}
      {r.status === "failed" && (
        <Pill tone="bad" wrap>
          Stage {n} regeneration failed: {r.error || "no reason given"}
        </Pill>
      )}
      {r.status === "cancelled" && <Pill>Stage {n} regeneration stopped</Pill>}
      <ErrorText error={stop.error} />
    </div>
  );
}

function WhyNot({ p }: { p: Path }) {
  const add = useEdit(p.id, (paperId: number) => paths.add(p.id, { paper_id: paperId }), "Added as a branch");
  if (!p.why_not.length) return null;
  return (
    <Card>
      <details>
        <summary className="cursor-pointer font-semibold">Why weren't these included?</summary>
        <ul className="mt-3 flex list-none flex-col gap-3 p-0">
          {p.why_not.map((w) => (
            <li key={w.paper_id} className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <b className="font-paper">{w.title}</b> <span className="text-muted">{w.year ?? ""}</span>
                <div className="text-xs text-muted">{w.reason}</div>
              </div>
              {p.status === "draft" && (
                <Button size="sm" onClick={() => add.mutate(w.paper_id)} disabled={add.isPending}>
                  Add as branch
                </Button>
              )}
            </li>
          ))}
        </ul>
        <ErrorText error={add.error} />
      </details>
    </Card>
  );
}

function Detail({ p, n, onExpand }: { p: Path; n: PathNode; onExpand: () => void }) {
  const navigate = useNavigate();
  const gate = useBuilderGate();
  const toast = useToast((s) => s.show);
  const openConcept = useConceptCard((s) => s.open);
  const remove = useEdit(p.id, () => paths.remove(p.id, n.id), "Removed. Add it back from “Why weren't these included?”");
  const setImpl = useEdit(p.id, (v: Impl) => paths.patchNode(p.id, n.id, { implementability: v }), "Implementability updated");
  const move = useEdit(p.id, (stage: number) => paths.patchNode(p.id, n.id, { stage }), "Moved");
  const fetch = useMutation({ mutationFn: () => import("../../lib/library").then((m) => m.lib.fetch({ paper_id: n.paper_id })), onSuccess: () => toast("Downloading the PDF…") });
  const draft = p.status === "draft";
  const cname = (id: number) => p.concepts.find((c) => c.id === id)?.name ?? "";
  const noInfluence = p.source === "openalex";
  const total = totalScore(n.scores, p.weights);
  const status = draft ? "draft" : (NODE_STATUS_LABEL[n.status] ?? n.status);
  const quizLabel = !n.quiz ? (n.carried ? "Retest" : "Quiz") : n.quiz.status === "submitted" ? `Quiz · ${Math.round((n.quiz.score ?? 0) * 100)}%` : n.quiz.status === "ready" ? "Take the quiz" : n.quiz.status === "generating" ? "Quiz (being written)" : "Quiz (retry)";
  return (
    <Card className="path-detail" role="region" aria-label="Paper details">
      <CardHeader
        title={
          <Label>
            Stage {n.stage + 1} · {n.spine ? "spine" : "branch"}
            {n.anchor ? " · anchor" : ""}
          </Label>
        }
        actions={<Pill tone={draft ? "neutral" : nodeTone(n.status)}>{status}</Pill>}
      />
      <div>
        <div className="ptitle">{n.title}</div>
        <div className="mt-1 text-xs text-muted">
          {[n.authors.slice(0, 3).join(", ") + (n.authors.length > 3 ? " et al." : ""), n.venue, n.year].filter(Boolean).join(" · ")}
        </div>
        {n.source && <div className="mt-0.5 font-mono text-xs text-muted">{n.source}</div>}
        {n.carried && <Carried note={n.carried} />}
      </div>
      <div className="flex flex-col gap-1.5" data-testid="detail-primary">
        <Toolbar>
          <PrimaryControl pathId={p.id} paperId={n.paper_id} state={n.primary} full />
          {n.passes && <PassDots strip={n.passes} />}
        </Toolbar>
        <span className="text-xs text-muted">{primaryNote(n.primary, n.anchor)}</span>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label>Why read this</Label>
        <p className="m-0">{n.why || "No note yet."}</p>
        {n.bridge && <p className="m-0 text-[13px] text-muted">↳ {n.bridge}</p>}
        {(n.focus || n.skip) && (
          <div className="text-[13px]">
            {n.focus && (
              <div>
                <b>Focus:</b> {n.focus}
              </div>
            )}
            {n.skip && (
              <div>
                <b>Skim or skip:</b> {n.skip}
              </div>
            )}
          </div>
        )}
      </div>
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between">
          <Label>Selection score</Label>
          <b className="tabular-nums">{total.toFixed(2)}</b>
        </div>
        <ScoreRows scores={n.scores} weights={p.weights} noInfluence={noInfluence} />
        <span className="text-xs text-muted">
          {fmtK(n.citations)} citations{n.reason ? ` · ${n.reason}` : ""}
        </span>
      </div>
      {(n.introduces.length > 0 || n.builds_on.length > 0) && (
        <div className="flex flex-col gap-1.5">
          {n.introduces.length > 0 && (
            <>
              <Label>Introduces</Label>
              <div className="flex flex-wrap gap-1.5">
                {n.introduces.map((c) => (
                  <button key={c} type="button" className="chip" onClick={() => openConcept({ id: c })}>
                    {cname(c)}
                  </button>
                ))}
              </div>
            </>
          )}
          {n.builds_on.length > 0 && (
            <>
              <Label>Builds on</Label>
              <div className="flex flex-wrap gap-1.5">
                {n.builds_on.map((c) => (
                  <button key={c} type="button" className="chip" onClick={() => openConcept({ id: c })}>
                    {cname(c)}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}
      <Toolbar>
        <Pill tone={n.impl ? IMPL_TONE[n.impl] : "neutral"}>{n.impl ? IMPL_LABEL[n.impl] : "Not tagged"}</Pill>
        <Menu label="Implementability" trigger="Change" buttonProps={{ variant: "ghost", size: "sm", "aria-label": "Change implementability" }} width={200}>
          {(close) =>
            (Object.keys(IMPL_LABEL) as Impl[]).map((k) => (
              <MenuItem key={k} onSelect={() => (close(), setImpl.mutate(k))}>
                {IMPL_LABEL[k]}
              </MenuItem>
            ))
          }
        </Menu>
        {n.dataset && <span className="text-xs text-muted">dataset: {n.dataset}</span>}
      </Toolbar>
      {draft && !n.spine && p.stages.length > 1 && (
        <Field label="Move to stage" htmlFor="move-stage">
          <select id="move-stage" value={n.stage} onChange={(e) => move.mutate(Number(e.target.value))} disabled={move.isPending}>
            {p.stages.map((s, i) => (
              <option key={i} value={i}>
                Stage {i + 1}: {s.title}
              </option>
            ))}
          </select>
        </Field>
      )}
      <Toolbar>
        {n.in_library ? (
          <Button
            variant="primary"
            size="sm"
            disabled={!draft && n.status === "locked"}
            title={!draft && n.status === "locked" ? (n.unlock_hint ?? undefined) : undefined}
            onClick={() => void navigate({ to: "/read/$paperId", params: { paperId: String(n.paper_id) }, search: draft ? {} : { node: n.id } })}
          >
            Read
          </Button>
        ) : draft || n.status === "locked" ? (
          <Button variant="primary" size="sm" disabled title={draft ? "Finalise the path to download stage 1" : (n.unlock_hint ?? undefined)}>
            Read
          </Button>
        ) : (
          <Button variant="primary" size="sm" onClick={() => fetch.mutate()} disabled={fetch.isPending}>
            Get PDF
          </Button>
        )}
        <Button
          size="sm"
          disabled={draft || n.status === "locked"}
          title={draft ? "Quizzes open once the path is finalised" : n.status === "locked" ? (n.unlock_hint ?? undefined) : undefined}
          onClick={() => void navigate({ to: "/paths/$pathId/papers/$nodeId/quiz", params: { pathId: p.id, nodeId: n.id } })}
        >
          {quizLabel}
        </Button>
        <Button
          size="sm"
          disabled={draft || !n.impl || n.impl === "theory"}
          title={draft ? "Guided reproduction opens once the path is finalised" : !n.impl || n.impl === "theory" ? "This paper has nothing to reproduce on its own" : "Guided reproduction: optional, never a step"}
          onClick={() => void navigate({ to: "/paths/$pathId/papers/$nodeId/reproduce", params: { pathId: p.id, nodeId: n.id }, search: {} })}
          data-testid="node-reproduce"
        >
          {n.reproduce?.status === "done" ? "✓ Reproduced" : "Reproduce"}
        </Button>
        {p.status === "active" && (
          <Button size="sm" disabled={Boolean(gate)} title={gate ?? "A new path from the papers citing this one, toward a direction you choose"} onClick={onExpand} data-testid="node-expand">
            Expand from this paper…
          </Button>
        )}
        {draft && (
          <Button variant="danger" size="sm" onClick={() => remove.mutate(undefined)} disabled={remove.isPending}>
            Remove from path
          </Button>
        )}
      </Toolbar>
      {p.status === "active" && gate && (
        <span className="text-xs text-muted" data-testid="builder-gate">
          {gate}{" "}
          <Link to="/preferences/providers" className="text-accent hover:underline">
            Set one up in Preferences
          </Link>
        </span>
      )}
      {n.expanded.length > 0 && <Expanded xs={n.expanded} />}
      {n.status === "locked" && !draft && n.unlock_hint && (
        <span className="text-xs text-muted" data-testid="unlock-hint">
          {n.unlock_hint}
        </span>
      )}
      {n.carried && !draft && (
        <span className="text-xs text-muted">
          {n.status === "done" ? "You passed this paper's quiz before, so it starts done here. " : "Your earlier quiz on this paper was below 70%. "}
          A retest that scores lower keeps your best score.
        </span>
      )}
      {n.status === "needs_review" && !n.carried && <span className="text-xs text-warn">Quiz below 70%: the misses are review cards, and a retake is offered.</span>}
      {n.status === "retake" && <span className="text-xs text-warn">This path requires a pass: retake the quiz to unlock what comes next.</span>}
      <ErrorText error={remove.error ?? setImpl.error ?? move.error ?? fetch.error} />
    </Card>
  );
}

function RequirePass({ p }: { p: Path }) {
  const set = useEdit(p.id, (v: boolean | null) => quizApi.requirePass(p.id, v), "Saved");
  const v = p.require_pass;
  return (
    <label className="flex items-center gap-2 text-[13px]" title="Off: a score under 70% still unlocks the next paper, adds review cards and offers a retake.">
      <input type="checkbox" checked={p.require_pass_effective} disabled={set.isPending} onChange={(e) => set.mutate(e.target.checked)} />
      Require a pass (70%) to unlock the next paper
      {v === null && <span className="text-xs text-muted">(default from Preferences → Habit)</span>}
    </label>
  );
}

function AddPaper({ p, open, onOpenChange }: { p: Path; open: boolean; onOpenChange: (v: boolean) => void }) {
  const [q, setQ] = useState("");
  const [ident, setIdent] = useState("");
  const list = useQuery({ queryKey: ["path-cands", p.id, q], queryFn: () => paths.candidates(p.id, q), enabled: open });
  const add = useEdit(p.id, (body: { paper_id?: number; ident?: string }) => paths.add(p.id, body), "Paper added");
  const done = { onSuccess: () => onOpenChange(false) };
  return (
    <Drawer open={open} onOpenChange={onOpenChange} title="Add a paper" description="It's placed by what it cites and builds on.">
      <div className="flex flex-col gap-4">
        <Field label="By arXiv id or DOI" htmlFor="add-ident">
          <Toolbar>
            <input id="add-ident" className="flex-1" value={ident} onChange={(e) => setIdent(e.target.value)} placeholder="1504.08083 or 10.1109/ICCV.2015.169" />
            <Button onClick={() => add.mutate({ ident }, done)} disabled={!ident.trim() || add.isPending}>
              Add
            </Button>
          </Toolbar>
        </Field>
        <Field label="From the candidate pool or your library" htmlFor="add-q">
          <input id="add-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search titles…" />
        </Field>
        <ErrorText error={add.error} />
        <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Papers you can add">
          {list.data?.map((c) => (
            <li key={c.paper_id} className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <span className="font-paper">{c.title}</span> <span className="text-muted">{c.year ?? ""}</span>
                <div className="text-xs text-muted">{c.from === "pool" ? `candidate · ${c.reason}` : "in your library"}</div>
              </div>
              <Button size="sm" onClick={() => add.mutate({ paper_id: c.paper_id }, done)} disabled={add.isPending}>
                Add
              </Button>
            </li>
          ))}
          {list.data?.length === 0 && <li className="text-[13px] text-muted">Nothing matches.</li>}
        </ul>
      </div>
    </Drawer>
  );
}

const EXT_LABEL: Record<string, string> = { frontier: "newer papers", deeper: "a deeper stage", weak_concept: "a weak concept", open_problem: "an open problem", question: "toward your question" };
const clip = (t: string, n = 90) => (t.length > n ? `${t.slice(0, n).trimEnd()}…` : t);

export function Lineage({ p }: { p: Path }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-muted" data-testid="lineage">
      {p.expansion && <ExpandedFrom p={p} />}
      {p.parent && !p.expansion && (
        <span>
          Extended from{" "}
          <Link to="/paths/$pathId" params={{ pathId: p.parent.id }} className="text-accent hover:underline">
            {p.parent.title}
          </Link>
          {p.extension_kind && p.extension_kind !== "question" ? ` · ${EXT_LABEL[p.extension_kind] ?? p.extension_kind}` : ""}
          {p.question && ` toward your question: “${clip(p.question.text)}”`}
        </span>
      )}
      {!p.parent && p.question && (
        <span>
          Built toward your question:{" "}
          <Link to="/research" search={{ item: p.question.id }} className="text-accent hover:underline">
            “{clip(p.question.text)}”
          </Link>
        </span>
      )}
      {p.parents.length > 0 && (
        <span>
          Combined from{" "}
          {p.parents.map((x, i) => (
            <span key={`${x.id}-${i}`}>
              {i > 0 && " · "}
              {x.id ? (
                <Link to="/paths/$pathId" params={{ pathId: x.id }} className="text-accent hover:underline">
                  {x.title}
                </Link>
              ) : (
                <span title="Deleted">{x.title}</span>
              )}
            </span>
          ))}
        </span>
      )}
      {p.combined_into.length > 0 && (
        <span>
          Combined into{" "}
          {p.combined_into.map((x, i) => (
            <span key={x.id}>
              {i > 0 && " · "}
              <Link to="/paths/$pathId" params={{ pathId: x.id }} className="text-accent hover:underline">
                {x.title || "Building…"}
              </Link>
            </span>
          ))}
        </span>
      )}
      {p.children.length > 0 && (
        <span>
          Extensions:{" "}
          {p.children.map((c, i) => (
            <span key={c.id}>
              {i > 0 && " · "}
              <Link to="/paths/$pathId" params={{ pathId: c.id }} className="text-accent hover:underline" data-testid="child-path">
                {c.title || "Building…"}
              </Link>
            </span>
          ))}
        </span>
      )}
    </div>
  );
}

/** An expansion's lineage: "Expanded from <seed> in <parent> · toward <direction>". The seed links to its node
 * on the parent; a removed seed or a deleted parent is said so. */
function ExpandedFrom({ p }: { p: Path }) {
  const x = p.expansion;
  if (!x) return null;
  const seed = x.seed ? (
    p.parent && x.parent_node_id ? (
      <Link to="/paths/$pathId" params={{ pathId: p.parent.id }} search={{ node: x.parent_node_id }} className="font-paper text-accent hover:underline" data-testid="expanded-from-seed">
        {x.seed.title}
      </Link>
    ) : (
      <span className="font-paper" data-testid="expanded-from-seed">
        {x.seed.title}
      </span>
    )
  ) : (
    <span data-testid="expanded-from-removed">a removed paper</span>
  );
  return (
    <span data-testid="expanded-from">
      Expanded from {seed}{" "}
      {p.parent ? (
        <>
          in{" "}
          <Link to="/paths/$pathId" params={{ pathId: p.parent.id }} className="text-accent hover:underline" data-testid="expanded-from-parent">
            {p.parent.title}
          </Link>
        </>
      ) : (
        <span data-testid="expanded-from-parent-gone">(its path was deleted)</span>
      )}{" "}
      · toward <b className="text-fg">{x.direction}</b>
    </span>
  );
}

/** The details panel's list of paths expanded from this paper: each with its status, or "k of n done". */
function Expanded({ xs }: { xs: PathNode["expanded"] }) {
  return (
    <div className="flex flex-col gap-1 rounded-[var(--radius-control)] bg-surface-2 px-3 py-2.5 text-[13px]" data-testid="detail-expanded" data-count={expandedCount(xs)}>
      <Label>Expanded</Label>
      {xs.map((x) => (
        <span key={x.id} data-status={x.status}>
          <Link to="/paths/$pathId" params={{ pathId: x.id }} className="text-accent hover:underline">
            {x.title || "Building…"}
          </Link>{" "}
          <span className={x.status === "failed" ? "text-bad" : "text-muted"}>· {x.status === "active" ? `${x.done} of ${x.total} done` : statusLabel(x.status)}</span>
        </span>
      ))}
    </div>
  );
}

/** A map of a field: each stage is one family of approaches, and each can become a path of its own. */
function Families({ p }: { p: Path }) {
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const qc = useQueryClient();
  const go = useMutation({
    mutationFn: (i: number) => openProblems.extend(p.id, "deeper", String(i)),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["paths"] });
      toast(`Building “${r.topic}”`);
      void navigate({ to: "/paths/$pathId", params: { pathId: r.id } });
    },
    onError: (e) => toast(e instanceof Error ? e.message : String(e)),
  });
  // one row per family; a family the spine comes back to covers more than one stage
  const fams: { approach: string; stages: number[] }[] = [];
  p.stages.forEach((s, i) => {
    if (!s.approach) return;
    const f = fams.find((x) => x.approach === s.approach);
    if (f) f.stages.push(i);
    else fams.push({ approach: s.approach, stages: [i] });
  });
  if (!fams.length) return null;
  const active = p.status === "active";
  return (
    <Card>
      <div className="flex flex-col gap-2" aria-label="Families of approaches" role="group">
        <h3>Families of approaches</h3>
        <span className="text-[12.5px] text-muted">
          This path maps the field. Pick a family to get a path of its own{active ? "." : " (finalise this path first)."}
        </span>
        <ul className="flex flex-col gap-1.5">
          {fams.map((f) => (
            <li key={f.approach} className="flex flex-wrap items-center justify-between gap-2" data-approach={f.approach}>
              <span className="text-[13px]">
                <b>{f.approach}</b>
                <span className="text-muted">
                  {" "}
                  · {f.stages.length === 1 ? "stage" : "stages"} {f.stages.map((i) => `${i + 1}: ${p.stages[i].title}`).join(", ")}
                </span>
              </span>
              <Button size="sm" disabled={!active || go.isPending} onClick={() => go.mutate(f.stages[0])}>
                Go deeper
              </Button>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  );
}

/** Extend…: a child path through the usual builder (docs/phases/M6.md §1.6). */
export function ExtendMenu({ p, onPaper }: { p: Path; onPaper: (n: PathNode) => void }) {
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const qc = useQueryClient();
  const gate = useBuilderGate();
  const [pick, setPick] = useState<null | "deeper" | "weak_concept" | "paper">(null);
  const [toward, setToward] = useState(false);
  const go = useMutation({
    mutationFn: ({ kind, ref }: { kind: ExtendKind; ref?: string }) => openProblems.extend(p.id, kind, ref),
    onSuccess: (r) => {
      setPick(null);
      void qc.invalidateQueries({ queryKey: ["paths"] });
      void qc.invalidateQueries({ queryKey: ["path", p.id] });
      toast(`Building “${r.topic}”`);
      void navigate({ to: "/paths/$pathId", params: { pathId: r.id } });
    },
    onError: (e) => toast(e instanceof Error ? e.message : String(e)),
  });
  const weak = [...p.concepts].filter((c) => c.mastery != null).sort((a, b) => (a.mastery ?? 1) - (b.mastery ?? 1));
  const concepts = weak.length ? weak : p.concepts;
  // expand from which paper: primary papers first, then the rest, each in path order (one row per paper)
  const seen = new Set<number>();
  const papers = [...p.nodes.filter((n) => n.primary === "primary"), ...p.nodes.filter((n) => n.primary !== "primary")].filter((n) => !seen.has(n.paper_id) && seen.add(n.paper_id));
  const TITLES = { deeper: "Go deeper on which stage?", weak_concept: "Which concept?", paper: "Expand from which paper?" } as const;
  return (
    <>
      <Menu label="Extend" trigger="Extend…" width={280} buttonProps={{ disabled: go.isPending || Boolean(gate), title: gate ?? undefined, "data-testid": "extend" } as never}>
        {(close) => (
          <>
            <MenuItem hint="last 12 months" onSelect={() => (close(), go.mutate({ kind: "frontier" }))}>
              Fresh papers on this topic
            </MenuItem>
            <MenuItem onSelect={() => (close(), setPick("deeper"))}>Go deeper on a stage…</MenuItem>
            <MenuItem hint="toward a topic" onSelect={() => (close(), setPick("paper"))}>
              From one paper…
            </MenuItem>
            <MenuItem onSelect={() => (close(), setPick("weak_concept"))} disabled={!p.concepts.length}>
              A concept you're weak on…
            </MenuItem>
            <MenuItem onSelect={() => (close(), void navigate({ to: "/paths/$pathId/open-problems", params: { pathId: p.id } }))} hint="after the debate">
              From an open problem
            </MenuItem>
            <hr className="my-1 border-line" />
            <MenuItem onSelect={() => (close(), setToward(true))} hint="your questions">
              Toward one of your questions…
            </MenuItem>
            <MenuItem onSelect={() => (close(), void navigate({ to: "/paths/new", search: { combine: p.id } }))} hint="one goal">
              Combine with other paths…
            </MenuItem>
          </>
        )}
      </Menu>
      <TowardQuestionDrawer p={p} open={toward} onOpenChange={setToward} />
      <Drawer open={pick !== null} onOpenChange={(v) => !v && setPick(null)} title={pick ? TITLES[pick] : ""} description={pick === "paper" ? "Primary papers first, then the rest of the path." : undefined}>
        <div data-testid="extend-pick">
          {pick === "deeper" && (
            <PickList
              label="Stages"
              disabled={go.isPending}
              items={p.stages.map((s, i) => ({ key: String(i), label: `Stage ${i + 1}: ${s.title}`, meta: s.approach || undefined }))}
              onPick={(k) => go.mutate({ kind: "deeper", ref: k })}
            />
          )}
          {pick === "weak_concept" && (
            <PickList
              label="Concepts"
              disabled={go.isPending}
              items={concepts.slice(0, 12).map((c) => ({ key: String(c.id), label: c.name, meta: c.mastery != null ? `${Math.round(c.mastery * 100)}%` : undefined }))}
              onPick={(k) => go.mutate({ kind: "weak_concept", ref: k })}
            />
          )}
          {pick === "paper" && (
            <PickList
              label="Papers"
              items={papers.map((n) => ({ key: n.id, label: <span className="font-paper">{n.title}</span>, meta: n.primary === "primary" ? "primary" : (n.year ?? ""), testId: `pick-paper-${n.paper_id}` }))}
              onPick={(k) => {
                const n = p.nodes.find((x) => x.id === k);
                setPick(null);
                if (n) onPaper(n);
              }}
            />
          )}
        </div>
      </Drawer>
    </>
  );
}

/** The path's last stage: the open-problems debate (unlocks when every spine paper is done). */
function LastStage({ p }: { p: Path }) {
  const spine = p.nodes.filter((n) => n.spine);
  const left = spine.filter((n) => n.status !== "done" && n.status !== "needs_review").length;
  return (
    <Card data-testid="last-stage">
      <CardHeader
        title={`Stage ${p.stages.length + 1}: Open problems`}
        badges={left ? <Pill>{left} spine paper{left === 1 ? "" : "s"} to go</Pill> : <Pill tone="acc">open</Pill>}
      />
      <p className="text-[13.5px] text-muted">
        Say what is still unsolved and why, defend it against a Socratic opponent, then see the problems the papers themselves name. 15 points.
      </p>
      <Toolbar>
        <Link to="/paths/$pathId/open-problems" params={{ pathId: p.id }} className="text-[13px] text-accent hover:underline" data-testid="last-stage-link">
          {left ? "See what's waiting" : "Start the open-problems stage →"}
        </Link>
      </Toolbar>
    </Card>
  );
}
