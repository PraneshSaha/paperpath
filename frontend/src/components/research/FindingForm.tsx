/** Record a finding (docs/phases/M11.md §11.4): what you learned about one or more questions, with your own
 * verdict and words, citing a run of the experiment if there is one. One finding is saved per question.
 * Opened from a question (Research → Board), from "Questions under test" or from a run on an experiment. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { findings, VERDICTS, type ResearchItem, type Verdict } from "../../lib/passes";
import type { ExpRun } from "../../lib/journal";
import { useToast } from "../toast";
import { MetricPicker } from "./Metrics";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Pill } from "../ui/pill";
import { Toolbar } from "../ui/toolbar";
import { PaperSearch } from "../PaperSearch";

export interface FindingTarget {
  /** the questions it can be about (an experiment's questions, or one question) */
  candidates: Pick<ResearchItem, "id" | "text">[];
  /** ticked to start with */
  itemIds: string[];
  experiment?: { id: string; runs: ExpRun[] } | null;
  runId?: string | null;
  /** the paper it cites, to start with (Record answer from a paper read for the question, M12) */
  paper?: { id: number; title: string } | null;
  /** the "This answers the question" box, ticked to start with */
  answers?: boolean;
}

export function FindingDrawer({ target, onClose }: { target: FindingTarget | null; onClose: () => void }) {
  return (
    <Drawer open={target !== null} onOpenChange={(v) => !v && onClose()} title="Record finding" description="What you learned, in your words. You set the verdict.">
      {target && <FindingForm key={`${target.itemIds.join(",")}:${target.runId ?? ""}`} target={target} onDone={onClose} />}
    </Drawer>
  );
}

export function FindingForm({ target, onDone, onSaved }: { target: FindingTarget; onDone: () => void; onSaved?: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [ids, setIds] = useState<string[]>(target.itemIds);
  const [verdict, setVerdict] = useState<Verdict | "">("");
  const [runId, setRunId] = useState(target.runId ?? "");
  const [body, setBody] = useState("");
  const [answers, setAnswers] = useState(target.answers ?? false);
  const [paper, setPaper] = useState(target.paper ?? null);
  const [findingPaper, setFindingPaper] = useState(false);
  const runs = target.experiment?.runs ?? [];
  const run = runs.find((r) => r.id === runId) ?? null;
  const [cite, setCite] = useState<string[]>(Object.keys(run?.metrics ?? {}));
  // the AI draft, kept to tell whether the words are still an unedited draft
  const [draftText, setDraftText] = useState<string | null>(null);
  const pickRun = (id: string) => {
    setRunId(id);
    setCite(Object.keys(runs.find((r) => r.id === id)?.metrics ?? {}));
  };
  const cited = run?.metrics ? Object.fromEntries(Object.entries(run.metrics).filter(([k]) => cite.includes(k))) : {};
  const draft = useMutation({
    mutationFn: () => findings.draft(runId, ids),
    onSuccess: (r) => {
      setBody(r.text);
      setDraftText(r.text);
    },
  });
  const save = useMutation({
    mutationFn: () =>
      findings.create({
        item_ids: ids,
        verdict: verdict as Verdict,
        body: body.trim(),
        answers,
        experiment_id: target.experiment?.id ?? null,
        run_id: runId || null,
        paper_id: paper?.id ?? null,
        metrics: Object.keys(cited).length ? cited : null,
        drafted: draftText !== null && body.trim() === draftText.trim(),
      }),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["bank"] });
      void qc.invalidateQueries({ queryKey: ["journal"] });
      toast(r.ids.length > 1 ? `Finding saved for ${r.ids.length} questions` : paper && answers ? "Answer recorded · question answered" : "Finding saved");
      onSaved?.();
      onDone();
    },
  });
  const missing = !ids.length ? "Tick a question" : !verdict ? "Pick a verdict" : !body.trim() ? "Write what you found" : null;
  const toggle = (id: string) => setIds((xs) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]));
  return (
    <div className="flex flex-col gap-4" data-testid="finding-form">
      <div className="flex flex-col gap-1.5">
        <span className="text-[12.5px] font-medium">About</span>
        {target.candidates.length > 1 ? (
          <ul aria-label="Questions" className="m-0 flex list-none flex-col gap-1 rounded-[var(--radius-control)] border border-line p-2">
            {target.candidates.map((c) => (
              <li key={c.id}>
                <label className="flex items-start gap-2 text-[13px]">
                  <input type="checkbox" className="mt-[3px]" checked={ids.includes(c.id)} onChange={() => toggle(c.id)} />
                  <span>{c.text}</span>
                </label>
              </li>
            ))}
          </ul>
        ) : (
          <p className="quote-line m-0">{target.candidates[0]?.text}</p>
        )}
        {target.candidates.length > 1 && <span className="text-[12px] text-muted">One finding is saved per ticked question.</span>}
      </div>
      <div className="flex flex-col gap-1.5">
        <span className="text-[12.5px] font-medium">Verdict (yours)</span>
        <Segmented label="Verdict" value={verdict} onChange={setVerdict} options={VERDICTS.map((v) => ({ value: v, label: v }))} />
      </div>
      {target.experiment && (
        <Field label="Evidence" htmlFor="finding-run">
          <select id="finding-run" value={runId} onChange={(e) => pickRun(e.target.value)}>
            <option value="">No run: by reading or reasoning</option>
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.id} · {r.status} · {new Date(r.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}
              </option>
            ))}
          </select>
          {run?.metrics && <MetricPicker metrics={run.metrics} value={cite} onChange={setCite} />}
          {run?.metrics_error && <span className="text-[12px] text-muted">metrics.json wasn't read: {run.metrics_error}</span>}
        </Field>
      )}
      <div className="flex flex-col gap-1.5" data-testid="finding-paper">
        <span className="text-[12.5px] font-medium">Paper</span>
        {paper ? (
          <span className="flex min-w-0 items-center gap-1.5">
            <Pill wrap className="max-w-full font-paper">
              {paper.title}
              <button type="button" aria-label="Don't cite this paper" className="text-muted hover:text-fg" onClick={() => setPaper(null)}>
                ×
              </button>
            </Pill>
          </span>
        ) : findingPaper ? (
          <PaperSearch onPick={(id, title) => (setPaper({ id, title }), setFindingPaper(false))} />
        ) : (
          <Button size="sm" variant="ghost" className="self-start" onClick={() => setFindingPaper(true)} data-testid="cite-paper">
            + Cite a paper
          </Button>
        )}
      </div>
      {run && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => draft.mutate()} disabled={!ids.length || draft.isPending} data-testid="draft-finding">
            {draft.isPending ? "Drafting…" : body.trim() ? "Redraft from this run" : "Draft from this run"}
          </Button>
          <span className="text-[12px] text-muted">Fills in the words for you to edit. The verdict stays yours.</span>
          <ErrorText error={draft.error} />
        </div>
      )}
      <Field label="Your words" htmlFor="finding-body">
        <textarea id="finding-body" rows={5} value={body} maxLength={20000} onChange={(e) => setBody(e.target.value)} placeholder="What you found, and what it rests on" autoFocus />
      </Field>
      {draftText !== null && body.trim() === draftText.trim() && (
        <span className="-mt-2 text-[12px] text-muted" data-testid="draft-note">
          Still the AI's draft: it counts as yours once you edit it.
        </span>
      )}
      <label className="flex items-center gap-2 text-[13px]">
        <input type="checkbox" checked={answers} onChange={(e) => setAnswers(e.target.checked)} data-testid="finding-answers" />
        This answers the question (moves it to Answered)
      </label>
      <Toolbar end>
        <span className="mr-auto text-[12px] text-muted">{missing ?? "Shows on the question, the experiment and the journal."}</span>
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button variant="primary" onClick={() => save.mutate()} disabled={Boolean(missing) || save.isPending} data-testid="save-finding">
          Save finding
        </Button>
      </Toolbar>
      <ErrorText error={save.error} />
    </div>
  );
}
