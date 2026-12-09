import { Link } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BookOpen } from "lucide-react";
import { useRef, useState } from "react";
import { useToast } from "../../components/toast";
import { ProgressPill } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { Pill, type Tone } from "../../components/ui/pill";
import { authorsLine, lib, STATUS_LABEL, type PaperItem } from "../../lib/library";

const TONE: Record<PaperItem["status"], Tone> = { unread: "neutral", reading: "acc", finished: "good", attention: "warn", metadata: "neutral" };

export function statusText(p: PaperItem): string {
  const f = p.file;
  if (p.status === "reading" && p.progress && f?.page_count) return `Reading · p. ${p.progress.last_page + 1}/${f.page_count}`;
  if (p.status !== "attention" || !f) return STATUS_LABEL[p.status];
  if (f.parse_status === "failed") return "Couldn't read this PDF";
  if (f.parse_status === "missing") return "File missing";
  if (f.identify_status === "needs_confirm") return "Is this the right paper?";
  return STATUS_LABEL[p.status];
}

/** One library row: title, authors, status, live job progress, and the action that row needs now. */
export function PaperRow({ paper: p, onDetails }: { paper: PaperItem; onDetails: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const upl = useRef<HTMLInputElement>(null);
  const done = () => void qc.invalidateQueries({ queryKey: ["library"] });
  const retry = useMutation({ mutationFn: () => lib.retry(p.id), onSuccess: done });
  const fetchPdf = useMutation({ mutationFn: () => lib.fetch({ paper_id: p.id }), onSuccess: done });
  const uploadPdf = useMutation({ mutationFn: (f: File) => lib.uploadFor(p.id, f), onSuccess: done });
  const remove = useMutation({
    mutationFn: () => lib.remove(p.id),
    onSuccess: () => {
      toast("Removed from your library");
      done();
    },
  });
  const f = p.file;
  const busy = p.job && (p.job.status === "running" || p.job.status === "queued");
  const readable = f && (f.parse_status === "parsed" || f.parse_status === "no_text" || f.parse_status === "parsing");
  const meta = [authorsLine(p.authors), p.year, p.venue].filter(Boolean).join(" · ");

  return (
    <Card tight data-testid={`paper-${p.id}`}>
      <CardHeader
        title={
          <button type="button" onClick={onDetails} className="min-w-0 text-left font-paper text-[15px] font-semibold hover:underline">
            {p.title}
          </button>
        }
        actions={
          <>
            {readable && (
              <Button size="sm" variant={p.status === "reading" ? "primary" : "default"} asChild>
                <Link to="/read/$paperId" params={{ paperId: String(p.id) }}>
                  <BookOpen size={14} strokeWidth={1.6} /> {p.status === "reading" ? "Continue" : "Read"}
                </Link>
              </Button>
            )}
            {f?.parse_status === "failed" && (
              <Button size="sm" onClick={() => retry.mutate()} disabled={retry.isPending}>
                Retry
              </Button>
            )}
            {!f && !busy && (
              <>
                <Button size="sm" onClick={() => fetchPdf.mutate()} disabled={fetchPdf.isPending}>
                  Get PDF
                </Button>
                <Button size="sm" variant="ghost" onClick={() => upl.current?.click()}>
                  Upload PDF
                </Button>
                <input ref={upl} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => e.target.files?.[0] && uploadPdf.mutate(e.target.files[0])} />
              </>
            )}
            {(f?.identify_status === "needs_confirm" || f?.identify_status === "unidentified") && f.parse_status === "parsed" && (
              <Button size="sm" variant="ghost" onClick={onDetails}>
                Identify…
              </Button>
            )}
            {confirmRemove ? (
              <>
                <Button size="sm" variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>
                  Remove
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(false)}>
                  Keep
                </Button>
              </>
            ) : (
              <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(true)} aria-label={`Remove ${p.title}`}>
                Remove
              </Button>
            )}
          </>
        }
      />
      {meta && <p className="text-[13px] text-muted">{meta}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {busy && p.job ? <ProgressPill stage={p.job.kind === "paper_fetch" ? "downloading" : p.job.stage} progress={p.job.progress} /> : <Pill tone={TONE[p.status]}>{statusText(p)}</Pill>}
        {f?.identify_status === "unidentified" && p.status !== "attention" && <Pill>Not identified</Pill>}
        {f?.source === "watched" && <Pill>watched folder</Pill>}
        {f?.page_count != null && (
          <span className="text-xs text-muted">
            {f.page_count} page{f.page_count === 1 ? "" : "s"}
          </span>
        )}
      </div>
      {confirmRemove && (
        <p className="text-[12.5px] text-muted">
          {f?.source === "watched"
            ? "Your file stays in its folder (PaperPath won't import it again). Notes and highlights are kept."
            : "Deletes PaperPath's copy of the PDF. Your notes and highlights are kept and come back if you add it again."}
        </p>
      )}
      {f?.parse_status === "failed" && f.parse_error && <p className="text-[13px] text-bad">{f.parse_error}</p>}
      <ErrorText error={retry.error || fetchPdf.error || uploadPdf.error || remove.error} />
    </Card>
  );
}
