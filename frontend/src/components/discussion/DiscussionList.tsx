/** A list of discussions (the Journal's Discussions tab, an experiment, a question, a paper in the reader). */
import { Link } from "@tanstack/react-router";
import { dayLabel } from "../../lib/journal";
import { useDiscussions, type DiscussionKind } from "../../lib/discussions";
import { Pill } from "../ui/pill";
import { Faces } from "./Turns";

const KIND: Record<DiscussionKind, string> = { experiment: "Experiment", question: "Question", journal: "Journal" };

export function DiscussionList({
  filter = {},
  empty,
  showAbout = true,
}: {
  filter?: { experiment_id?: string; item_id?: string; paper_id?: number; kind?: DiscussionKind };
  empty?: string;
  showAbout?: boolean;
}) {
  const q = useDiscussions(filter);
  const rows = q.data?.discussions ?? [];
  if (q.isPending) return null;
  if (!rows.length) return empty ? <p className="m-0 text-[13px] text-muted">{empty}</p> : null;
  return (
    <div className="flex flex-col gap-2" data-testid="discussion-list">
      {rows.map((d) => (
        <Link key={d.id} to="/discussions/$id" params={{ id: d.id }} className="drow" data-discussion={d.id}>
          <span className="flex items-center justify-between gap-2">
            <b className="min-w-0 truncate">{d.title}</b>
            <Faces members={d.members} />
          </span>
          <span className="flex flex-wrap items-center gap-1.5 text-[12.5px] text-muted">
            {d.preset === "look_back" ? "Look back" : KIND[d.kind]}
            {showAbout && d.kind !== "journal" && d.about.label !== d.title && <> · {d.about.label}</>}
            {" · "}
            {d.turns} turn{d.turns === 1 ? "" : "s"}
            {d.written_up && " · written up"} · {dayLabel(d.updated_at)}
            {d.running && <Pill tone="acc">talking</Pill>}
          </span>
        </Link>
      ))}
    </div>
  );
}
