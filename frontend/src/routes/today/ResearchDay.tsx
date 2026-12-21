/** Today's research day card (docs/phases/M10b.md): five research habits, each ticked only by work done
 * in the app. Rows 2, 4 and 5 can write the real thing in place (a question, a journal note, an idea);
 * rows 1 and 3 link to the active experiment, since only a run there ticks them. */
import { Link } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Card, Label } from "../../components/ui/card";
import { ErrorText } from "../../components/ui/field";
import { habit, type ResearchDay as Day, type ResearchItem, type ResearchLink } from "../../lib/learn";
import { cn } from "../../lib/utils";

const WRITE: Record<string, { placeholder: string; made: string; hint: string }> = {
  uncertainty: {
    placeholder: "A question you're looking into…",
    made: "a question on the Research board",
    hint: "Or: a turn in a discussion or the Socratic debate, a question you ask on a paper.",
  },
  learned: {
    placeholder: "What you learned, in your words…",
    made: "a journal note",
    hint: "Or: any journal note you write, a discussion you write up, a saved reply you edit.",
  },
  next: {
    placeholder: "The next smallest experiment…",
    made: "an experiment idea on the Research board",
    hint: "Or: an idea added on the Research board, an experiment testing one.",
  },
};
const RUN_HINT: Record<string, string> = {
  built: "Ticks when a run of code you changed today succeeds.",
  experiment: "Ticks when an experiment run finishes, or you write notes on a run.",
};

function time(at: string | null) {
  if (!at) return "";
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function Target({ link, children }: { link: ResearchLink | null; children: string }) {
  const cls = "text-accent underline-offset-2 hover:underline";
  if (!link) return <span>{children}</span>;
  switch (link.to) {
    case "experiment":
      return <Link className={cls} to="/journal/$expId" params={{ expId: String(link.id) }}>{children}</Link>;
    case "discussion":
      return <Link className={cls} to="/discussions/$id" params={{ id: String(link.id) }}>{children}</Link>;
    case "paper":
      return <Link className={cls} to="/read/$paperId" params={{ paperId: String(link.id) }}>{children}</Link>;
    case "item":
      return <Link className={cls} to="/research" search={{ item: String(link.id) }}>{children}</Link>;
    case "entry":
      return <Link className={cls} to="/research" search={{ view: "journal" }}>{children}</Link>;
    case "path":
      return <Link className={cls} to="/paths/$pathId" params={{ pathId: String(link.id) }}>{children}</Link>;
    default:
      return <span>{children}</span>;
  }
}

function Row({ it, exp }: { it: ResearchItem; exp: Day["experiment"] }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [text, setText] = useState("");
  const w = WRITE[it.id];
  const save = useMutation({
    mutationFn: () => habit.writeResearch(it.id, text.trim()),
    onSuccess: () => {
      setText("");
      toast(`Saved as ${w?.made}. +3 research points`);
      void qc.invalidateQueries({ queryKey: ["today"] });
    },
  });
  return (
    <div className="rd-item" data-testid={`rd-${it.id}`} data-ticked={it.ticked ? "1" : "0"}>
      <span className={cn("rd-box", it.ticked && "on")} aria-hidden="true">
        {it.ticked && <Check size={12} strokeWidth={3} />}
      </span>
      <span className={cn("text-[14px]", it.ticked && "text-muted")}>
        <span className="sr-only">{it.ticked ? "Done: " : "Not yet: "}</span>
        {it.label}
      </span>
      <span className={cn("rd-pts", it.ticked && "on")}>{it.ticked ? "+3" : "3 pts"}</span>
      {it.ticked ? (
        <span className="rd-ev">
          {it.source && <span className="rd-src">{it.source}</span>}
          <Target link={it.link}>{it.text ?? "Done"}</Target>
          {it.at && <span>· {time(it.at)}</span>}
        </span>
      ) : w ? (
        <>
          <form
            className="rd-write"
            onSubmit={(e) => {
              e.preventDefault();
              if (text.trim()) save.mutate();
            }}
          >
            <input aria-label={w.placeholder} placeholder={w.placeholder} value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} />
            <Button size="sm" type="submit" disabled={!text.trim() || save.isPending}>
              Save
            </Button>
          </form>
          <span className="rd-ev">
            Saves {w.made}. {w.hint}
          </span>
          {save.error && (
            <span className="rd-ev">
              <ErrorText error={save.error} />
            </span>
          )}
        </>
      ) : (
        <span className="rd-ev">
          {exp ? (
            <Link className="text-accent underline-offset-2 hover:underline" to="/journal/$expId" params={{ expId: exp.id }}>
              Open {exp.title} →
            </Link>
          ) : (
            <Link className="text-accent underline-offset-2 hover:underline" to="/research" search={{ view: "journal" }}>
              Start an experiment →
            </Link>
          )}
          <span>{RUN_HINT[it.id]}</span>
        </span>
      )}
    </div>
  );
}

export function ResearchDayCard({ day }: { day: Day }) {
  if (!day.on) return null;
  return (
    <Card role="region" aria-labelledby="rd-h" data-testid="research-day" className="gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <span id="rd-h">
            <Label>Research day</Label>
          </span>
          <div className="text-[13px] tabular-nums text-muted" data-testid="rd-count">
            <b className="text-lg text-fg">{day.done}</b> of {day.items.length} · {day.points} of {day.max} points
          </div>
        </div>
        <span className="text-xs text-muted">Ticked by what you do in PaperPath: runs, findings, the journal, discussions, the Research board.</span>
      </div>
      <div className="rd-meter" aria-hidden="true">
        {day.items.map((it) => (
          <i key={it.id} className={it.ticked ? "on" : ""} />
        ))}
      </div>
      <div className="flex flex-col">
        {day.items.map((it) => (
          <Row key={it.id} it={it} exp={day.experiment} />
        ))}
      </div>
    </Card>
  );
}
