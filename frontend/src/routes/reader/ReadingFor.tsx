/** Reading a paper for a question (docs/phases/M12.md §12.1 7–8): opened from Find answers' Read now
 * (`/read/<id>?item=<question>`). The question stays pinned at the top of the Questions tab, with Record answer
 * (the finding form, this paper cited), Not relevant and the way back to the list. Also shown beside the
 * no-PDF empty state, so a paper without a PDF can still be answered from. */
import { Link, useNavigate } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FindingForm } from "../../components/research/FindingForm";
import { VerdictPill } from "../../components/research/Findings";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { ErrorText } from "../../components/ui/field";
import { answers, useAnswers } from "../../lib/answers";
import { bank } from "../../lib/passes";

export function ReadingFor({ itemId, paperId, paperTitle }: { itemId: string; paperId: number; paperTitle: string }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const [recording, setRecording] = useState(false);
  const item = useQuery({ queryKey: ["bank", "item", itemId], queryFn: () => bank.get(itemId) });
  const cand = useAnswers(itemId, true).data?.candidates.find((c) => c.paper_id === paperId) ?? null;
  const dismiss = useMutation({
    mutationFn: () => answers.dismiss(cand?.id ?? "", true),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["answers", itemId] });
      void qc.invalidateQueries({ queryKey: ["bank"] });
      const id = cand?.id ?? "";
      toast("Dismissed: not relevant", { label: "Undo", run: () => void answers.dismiss(id, false).then(() => qc.invalidateQueries({ queryKey: ["answers", itemId] })) });
      void navigate({ to: "/research", search: { item: itemId, answers: 1 } });
    },
  });
  const it = item.data;
  if (!it) return <ErrorText error={item.error} />;
  const mine = it.findings.filter((f) => f.paper?.id === paperId);
  const src = it.source;
  return (
    <section aria-label="Reading for your question" className="flex flex-col gap-2 rounded-[var(--radius-card)] border border-accent bg-accent-weak p-2.5 text-[13px]" data-testid="reading-for">
      <span className="text-[11px] font-semibold uppercase tracking-wide text-accent">Reading for your question</span>
      <span>{it.text}</span>
      {src && (
        <span className="text-[12px] text-muted">
          From {src.paper_title ? src.paper_title.split(":")[0] : "your notes"}
          {src.label ? ` · ${src.label}` : ""}
        </span>
      )}
      {mine.length > 0 &&
        mine.map((f) => (
          <div key={f.id} className="flex flex-col items-start gap-0.5 border-l-[3px] border-good pl-2" data-testid="recorded-answer">
            <VerdictPill f={f} />
            <span className="line-clamp-4">{f.body}</span>
          </div>
        ))}
      {recording ? (
        <div className="rounded-[var(--radius-control)] border border-line bg-surface p-2.5">
          <FindingForm target={{ candidates: [it], itemIds: [it.id], paper: { id: paperId, title: paperTitle }, answers: true }} onDone={() => setRecording(false)} onSaved={() => void qc.invalidateQueries({ queryKey: ["bank", "item", itemId] })} />
        </div>
      ) : (
        <span className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="primary" onClick={() => setRecording(true)} data-testid="record-answer">
            {mine.length ? "Record another" : "Record answer"}
          </Button>
          {cand && !cand.dismissed && !mine.length && (
            <Button size="sm" variant="ghost" onClick={() => dismiss.mutate()} disabled={dismiss.isPending} data-testid="pinned-not-relevant">
              Not relevant
            </Button>
          )}
        </span>
      )}
      <Link to="/research" search={{ item: itemId, answers: 1 }} className="self-start text-[12px] text-accent hover:underline" data-testid="back-to-answers">
        ← Back to possible answers
      </Link>
      <ErrorText error={dismiss.error} />
    </section>
  );
}
