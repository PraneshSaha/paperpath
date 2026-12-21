/** Record a finding (docs/phases/M11.md §11.4): what you learned about one or more questions, with your own
 * verdict and words, citing a run of the experiment if there is one. One finding is saved per question.
 * Opened from a question (Research → Board), from "Questions under test" or from a run on an experiment. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { findings, VERDICTS, type ResearchItem, type Verdict } from "../../lib/passes";
import type { ExpRun } from "../../lib/journal";
import { useToast } from "../toast";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { Toolbar } from "../ui/toolbar";

export interface FindingTarget {
  /** the questions it can be about (an experiment's questions, or one question) */
  candidates: Pick<ResearchItem, "id" | "text">[];
  /** ticked to start with */
  itemIds: string[];
  experiment?: { id: string; runs: ExpRun[] } | null;
  runId?: string | null;
}

export function FindingDrawer({ target, onClose }: { target: FindingTarget | null; onClose: () => void }) {
  return (
    <Drawer open={target !== null} onOpenChange={(v) => !v && onClose()} title="Record finding" description="What you learned, in your words. You set the verdict.">
      {target && <FindingForm key={`${target.itemIds.join(",")}:${target.runId ?? ""}`} target={target} onDone={onClose} />}
    </Drawer>
  );
}

function FindingForm({ target, onDone }: { target: FindingTarget; onDone: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [ids, setIds] = useState<string[]>(target.itemIds);
  const [verdict, setVerdict] = useState<Verdict | "">("");
  const [runId, setRunId] = useState(target.runId ?? "");
  const [body, setBody] = useState("");
  const [answers, setAnswers] = useState(false);
  const runs = target.experiment?.runs ?? [];
  const save = useMutation({
    mutationFn: () =>
      findings.create({ item_ids: ids, verdict: verdict as Verdict, body: body.trim(), answers, experiment_id: target.experiment?.id ?? null, run_id: runId || null }),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["bank"] });
      void qc.invalidateQueries({ queryKey: ["journal"] });
      toast(r.ids.length > 1 ? `Finding saved for ${r.ids.length} questions` : "Finding saved");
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
          <select id="finding-run" value={runId} onChange={(e) => setRunId(e.target.value)}>
            <option value="">No run: by reading or reasoning</option>
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.id} · {r.status} · {new Date(r.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}
              </option>
            ))}
          </select>
        </Field>
      )}
      <Field label="Your words" htmlFor="finding-body">
        <textarea id="finding-body" rows={5} value={body} maxLength={20000} onChange={(e) => setBody(e.target.value)} placeholder="What you found, and what it rests on" autoFocus />
      </Field>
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
