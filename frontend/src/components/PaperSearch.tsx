/** Find a paper in your library and pick it (Questions' "Link paper", an experiment's papers, a note's paper). */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { lib } from "../lib/library";
import { ErrorText } from "./ui/field";

export function PaperSearch({ onPick, exclude = [], error }: { onPick: (paperId: number, title: string) => void; exclude?: number[]; error?: unknown }) {
  const [query, setQuery] = useState("");
  const found = useQuery({ queryKey: ["library", "link", query], queryFn: () => lib.list({ q: query }), enabled: query.trim().length > 1 });
  const have = new Set(exclude);
  return (
    <div className="flex flex-col gap-1.5 rounded-[var(--radius-control)] border border-line p-2" data-testid="paper-search">
      <input aria-label="Find a paper in your library" placeholder="Find a paper in your library…" value={query} onChange={(e) => setQuery(e.target.value)} autoFocus />
      <ul className="flex flex-col gap-1">
        {(found.data?.items ?? [])
          .filter((p) => !have.has(p.id))
          .slice(0, 6)
          .map((p) => (
            <li key={p.id}>
              <button type="button" className="w-full rounded-md px-2 py-1 text-left text-[13px] hover:bg-surface-2" onClick={() => onPick(p.id, p.title)}>
                <span className="font-paper">{p.title}</span> <span className="text-muted">{p.year ?? ""}</span>
              </button>
            </li>
          ))}
      </ul>
      <ErrorText error={error ?? found.error} />
    </div>
  );
}
