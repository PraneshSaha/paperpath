import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card, CardHeader, Label } from "../../components/ui/card";
import { Drawer } from "../../components/ui/drawer";
import { ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { authorsLine, lib, type PaperDetail } from "../../lib/library";

/** Paper details: metadata, identification ("Is this…?"), files. */
export function PaperDrawer({ paperId, onClose }: { paperId: number | null; onClose: () => void }) {
  const q = useQuery({ queryKey: ["library", "paper", paperId], queryFn: () => lib.paper(paperId!), enabled: paperId != null });
  return (
    <Drawer open={paperId != null} onOpenChange={(v) => !v && onClose()} title={q.data?.title ?? "Paper"} description={q.data ? authorsLine(q.data.authors, 6) : undefined}>
      <QueryState pending={q.isPending} error={q.error}>
        {q.data && <Details p={q.data} onClose={onClose} />}
      </QueryState>
    </Drawer>
  );
}

function Details({ p, onClose }: { p: PaperDetail; onClose: () => void }) {
  const f = p.file;
  return (
    <>
      <dl className="kv">
        {p.year && (
          <>
            <dt>Year</dt>
            <dd>{p.year}</dd>
          </>
        )}
        {p.venue && (
          <>
            <dt>Venue</dt>
            <dd>{p.venue}</dd>
          </>
        )}
        {p.arxiv_id && (
          <>
            <dt>arXiv</dt>
            <dd>{p.arxiv_id}</dd>
          </>
        )}
        {p.doi && (
          <>
            <dt>DOI</dt>
            <dd className="break-all">{p.doi}</dd>
          </>
        )}
        {p.citation_count != null && (
          <>
            <dt>Cited by</dt>
            <dd>{p.citation_count.toLocaleString()}</dd>
          </>
        )}
        {f && (
          <>
            <dt>File</dt>
            <dd className="break-all">
              {f.name ?? "paper.pdf"} {f.in_place ? "(in your watched folder; read-only)" : "(PaperPath's copy)"}
            </dd>
          </>
        )}
      </dl>
      {(p.tldr || p.abstract) && (
        <div className="flex flex-col gap-1">
          <Label>{p.tldr ? "TL;DR" : "Abstract"}</Label>
          <p className="font-paper text-[14.5px] leading-relaxed">{p.tldr ?? p.abstract}</p>
        </div>
      )}
      {f && (f.identify_status === "needs_confirm" || f.identify_status === "unidentified") && <Identify p={p} onClose={onClose} />}
      {f?.parse_status === "parsed" || f?.parse_status === "no_text" ? (
        <Toolbar>
          <Button variant="primary" asChild>
            <Link to="/read/$paperId" params={{ paperId: String(p.id) }}>
              Read
            </Link>
          </Button>
        </Toolbar>
      ) : null}
    </>
  );
}

function Identify({ p, onClose }: { p: PaperDetail; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [id, setId] = useState("");
  const done = (msg: string) => {
    toast(msg);
    void qc.invalidateQueries({ queryKey: ["library"] });
  };
  const pick = useMutation({ mutationFn: (choice: number) => lib.identify(p.id, { choice }), onSuccess: () => (done("Paper identified"), onClose()) });
  const byId = useMutation({
    mutationFn: () => lib.identify(p.id, /^10\./.test(id.trim()) ? { doi: id.trim() } : { arxiv_id: id.trim() }),
    onSuccess: () => (done("Paper identified"), onClose()),
  });
  const keep = useMutation({ mutationFn: () => lib.identify(p.id, { keep_unidentified: true }), onSuccess: () => done("Kept as is") });
  const again = useMutation({ mutationFn: () => lib.identify(p.id, { again: true }), onSuccess: () => done("Looking it up again…") });
  return (
    <Card>
      <CardHeader title={<h3>{p.file?.identify_status === "needs_confirm" ? "Is this the right paper?" : "Which paper is this?"}</h3>} badges={<Pill tone="warn">needs you</Pill>} />
      {p.candidates.length > 0 ? (
        <ul className="flex flex-col gap-2" aria-label="Candidates">
          {p.candidates.map((c, i) => (
            <li key={`${c.title}-${i}`} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 rounded-md border border-line p-2.5">
              <div className="min-w-0">
                <div className="font-paper font-semibold">{c.title}</div>
                <div className="text-xs text-muted">
                  {[authorsLine(c.authors), c.year, `${Math.round(c.score * 100)}% match`].filter(Boolean).join(" · ")}
                </div>
              </div>
              <Button size="sm" onClick={() => pick.mutate(i)} disabled={pick.isPending}>
                This one
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <Callout>No close match was found online. You can give its arXiv id or DOI, or keep it as it is.</Callout>
      )}
      <Field label="arXiv id or DOI" htmlFor="ident-id" hint="e.g. 1504.08083 or 10.1109/ICCV.2015.169">
        <Toolbar>
          <input id="ident-id" value={id} onChange={(e) => setId(e.target.value)} className="min-w-0 flex-1" />
          <Button onClick={() => byId.mutate()} disabled={!id.trim() || byId.isPending}>
            Use this id
          </Button>
        </Toolbar>
      </Field>
      <Toolbar>
        <Button variant="ghost" onClick={() => keep.mutate()} disabled={keep.isPending}>
          Keep it as is
        </Button>
        <Button variant="ghost" onClick={() => again.mutate()} disabled={again.isPending}>
          Look it up again
        </Button>
      </Toolbar>
      <ErrorText error={pick.error || byId.error || keep.error || again.error} />
    </Card>
  );
}
