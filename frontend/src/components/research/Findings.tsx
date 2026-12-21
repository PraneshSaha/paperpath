/** A question's findings (M11): verdict, whether it answers the question, what it rests on, your words. The
 * same list on the Board's question, in "Questions under test" and anywhere else a question is shown. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { findings, type Finding } from "../../lib/passes";
import { VERDICT_TONE } from "../journal/Entry";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";
import { Pill } from "../ui/pill";

export function VerdictPill({ f }: { f: Pick<Finding, "verdict" | "answers"> }) {
  return (
    <Pill tone={VERDICT_TONE[f.verdict]} data-testid="verdict">
      {f.verdict}
      {f.answers ? " · answers it" : ""}
    </Pill>
  );
}

export function FindingList({ list, hideExperiment }: { list: Finding[]; hideExperiment?: string }) {
  if (!list.length) return null;
  return (
    <ul className="m-0 flex list-none flex-col gap-1.5 p-0" aria-label="Findings">
      {list.map((f) => (
        <FindingRow key={f.id} f={f} hideExperiment={hideExperiment} />
      ))}
    </ul>
  );
}

function FindingRow({ f, hideExperiment }: { f: Finding; hideExperiment?: string }) {
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["bank"] });
    void qc.invalidateQueries({ queryKey: ["journal"] });
  };
  const answers = useMutation({ mutationFn: () => findings.update(f.id, { answers: !f.answers }), onSuccess: refresh });
  const remove = useMutation({ mutationFn: () => findings.remove(f.id), onSuccess: refresh });
  const x = f.experiment;
  return (
    <li className="flex flex-col gap-1 border-l-[3px] border-line pl-2.5 text-[13px]" data-testid="finding">
      <span className="flex flex-wrap items-center gap-1.5 text-[12px] text-muted">
        <VerdictPill f={f} />
        {x && x.id !== hideExperiment && (x.removed ? <span>{x.title} (removed)</span> : <Link to="/journal/$expId" params={{ expId: x.id }} className="text-accent hover:underline">{x.title}</Link>)}
        {f.run_id && <span>· {f.run_id}</span>}
        {f.paper && <span>· {f.paper.title}</span>}
        {!x && !f.run_id && !f.paper && <span>by reading</span>}
        <span className="ml-auto flex items-center gap-1">
          <Button size="sm" variant="ghost" onClick={() => answers.mutate()} disabled={answers.isPending} title={f.answers ? "It no longer answers the question" : "It answers the question"}>
            {f.answers ? "Doesn't answer it" : "Answers it"}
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
            <Button size="sm" variant="ghost" aria-label="Delete finding" onClick={() => setConfirm(true)}>
              <Trash2 size={13} strokeWidth={1.6} />
            </Button>
          )}
        </span>
      </span>
      <span className="whitespace-pre-wrap">{f.body}</span>
      {f.metrics && <span className="font-mono text-[12px] text-muted">{Object.entries(f.metrics).map(([k, v]) => `${k} ${v}`).join(" · ")}</span>}
      <ErrorText error={answers.error ?? remove.error} />
    </li>
  );
}
