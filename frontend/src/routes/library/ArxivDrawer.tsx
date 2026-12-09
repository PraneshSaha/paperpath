import { Link } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Card } from "../../components/ui/card";
import { Drawer } from "../../components/ui/drawer";
import { ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { Toolbar } from "../../components/ui/toolbar";
import { authorsLine, lib, type ArxivHit } from "../../lib/library";

const ARXIV_ID = /^(arxiv:)?\s*(\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?\/\d{7})(v\d+)?$/i;

/** Search arXiv and add papers. arXiv asks for one request every 3 s, so results come a page at a time. */
export function ArxivDrawer({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<ArxivHit[] | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [added, setAdded] = useState<Record<string, number>>({});
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);

  const search = useMutation({
    mutationFn: (start: number) => lib.arxivSearch(q.trim(), start),
    onSuccess: (out, start) => {
      setHits((h) => (start ? [...(h ?? []), ...out.items] : out.items));
      setNext(out.next);
    },
  });
  const add = useMutation({
    mutationFn: (arxiv_id: string) => lib.fetch({ arxiv_id }),
    onSuccess: (out, arxiv_id) => {
      setAdded((a) => ({ ...a, [arxiv_id]: out.paper_id }));
      toast(out.already ? "Already in your library" : "Added: downloading the PDF");
      void qc.invalidateQueries({ queryKey: ["library"] });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const t = q.trim();
    const m = ARXIV_ID.exec(t);
    if (m) add.mutate(m[2]);
    else if (t.length >= 2) search.mutate(0);
  };

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title="Add from arXiv" description="Search by words, or paste an arXiv id to add it directly.">
      <form onSubmit={submit}>
        <Field label="Search arXiv" htmlFor="arxiv-q" hint="Supports arXiv syntax too: ti:transformer, au:hinton, cat:cs.CV">
          <Toolbar>
            <input id="arxiv-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="region proposal networks" className="min-w-0 flex-1" autoFocus />
            <Button type="submit" variant="primary" disabled={q.trim().length < 2 || search.isPending || add.isPending}>
              {ARXIV_ID.test(q.trim()) ? "Add" : "Search"}
            </Button>
          </Toolbar>
        </Field>
      </form>
      {search.isPending && <p className="text-muted">Searching arXiv…</p>}
      <ErrorText error={search.error || add.error} />
      {hits && !hits.length && <p className="text-muted">No results.</p>}
      {hits && hits.length > 0 && (
        <ul className="flex flex-col gap-2" aria-label="arXiv results">
          {hits.map((h) => {
            const pid = added[h.arxiv_id] ?? h.in_library;
            return (
              <li key={h.arxiv_id}>
                <Card tight>
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-paper text-[14.5px] font-semibold">{h.title}</div>
                      <div className="text-xs text-muted">{[authorsLine(h.authors), h.year, h.arxiv_id].filter(Boolean).join(" · ")}</div>
                    </div>
                    {pid ? (
                      <Pill tone="good">
                        <Link to="/read/$paperId" params={{ paperId: String(pid) }}>
                          In library
                        </Link>
                      </Pill>
                    ) : (
                      <Button size="sm" onClick={() => add.mutate(h.arxiv_id)} disabled={add.isPending && add.variables === h.arxiv_id}>
                        Add
                      </Button>
                    )}
                  </div>
                  {h.abstract && <p className="line-clamp-3 text-[13px] text-muted">{h.abstract}</p>}
                </Card>
              </li>
            );
          })}
        </ul>
      )}
      {next != null && (
        <Button onClick={() => search.mutate(next)} disabled={search.isPending} className="self-start">
          More results
        </Button>
      )}
    </Drawer>
  );
}
