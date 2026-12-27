/** An experiment's milestones (M15 §15.6.3): Started coding → First run → Done, with each segment's active and
 * elapsed time between them ("so far" while open). Dropped greys the strip out; an unrecorded milestone says
 * why; an approximate Started coding says it was found at run time. */
import { formatSpan, shortDate, type Milestones, type Segment } from "../../lib/speed";
import { Card, CardHeader, Label } from "../ui/card";

function segText(s: Segment, recFrom: string | null): string {
  if (s.elapsed_s == null) return "";
  const el = `${formatSpan(s.elapsed_s, "elapsed")}${s.open ? " so far" : ""}`;
  if (s.active_s == null) return `${el} · active from ${recFrom ? shortDate(recFrom) : "now"} on`;
  return `${formatSpan(s.active_s)} active · ${el}`;
}

function Step({ title, state, sub, testId }: { title: string; state: "on" | "off" | "unknown"; sub: string; testId: string }) {
  return (
    <div className="ms-step" data-testid={testId} data-state={state}>
      <b>
        <i className="ms-dot" data-s={state} aria-hidden />
        {title}
      </b>
      <span>{sub}</span>
    </div>
  );
}

function Seg({ s, text }: { s: Segment; text: string }) {
  return (
    <div className="ms-seg" data-s={s.open ? "open" : s.elapsed_s != null ? "done" : "none"} data-testid={`ms-seg-${s.name}`}>
      <i aria-hidden />
      {text}
    </div>
  );
}

function why(m: Milestones): string {
  if (m.status === "dropped") return "Dropped: left out of every experiment trend.";
  const parts: string[] = [];
  if (m.not_recorded.includes("coding"))
    parts.push("When you started coding wasn't recorded: file times change on every save, so they can't say when coding began. From now on the first changed file or code cell sets it.");
  if (m.coding_approx) parts.push("Started coding was found when the code first ran: it was edited outside the app, so it's the latest it could have been and stays out of the trend.");
  if (m.first_run_at && m.recording_from && Date.parse(m.first_run_at) < Date.parse(m.recording_from) && m.first_run_kind === "cell") parts.push(`First run comes from the first notebook cell's request time (${shortDate(m.first_run_at, true)}).`);
  if (m.not_recorded.includes("done")) parts.push("It was marked done before this was recorded, so its done time isn't known.");
  if (!m.coding_at && !m.first_run_at) parts.push("Started coding is your first changed file or code cell; creating the experiment and its starter files doesn't count.");
  return parts.join(" ");
}

export function MilestoneStrip({ m }: { m: Milestones }) {
  const [cr, rd] = m.segments;
  const coding = m.coding_at
    ? { state: "on" as const, sub: `${shortDate(m.coding_at, true)}${m.coding_approx ? " · by this time (edited outside the app)" : ""}` }
    : m.not_recorded.includes("coding")
      ? { state: "unknown" as const, sub: `not recorded${m.first_run_at ? ` · at or before ${shortDate(m.first_run_at, true)}` : ""}` }
      : { state: "off" as const, sub: "not yet" };
  const run = m.first_run_at ? { state: "on" as const, sub: `${shortDate(m.first_run_at, true)} · ${m.first_run_kind === "cell" ? "notebook cell" : "command run"}` } : { state: "off" as const, sub: "not yet" };
  const done =
    m.status === "dropped"
      ? { state: "off" as const, sub: "dropped" }
      : m.done_at
        ? { state: "on" as const, sub: shortDate(m.done_at, true) }
        : m.not_recorded.includes("done")
          ? { state: "unknown" as const, sub: "done (time not recorded)" }
          : { state: "off" as const, sub: "not yet" };
  const crText = m.not_recorded.includes("coding") ? "coding → first run · not recorded" : segText(cr, m.recording_from);
  const text = why(m);
  return (
    <Card data-testid="milestones">
      <CardHeader title={<Label>Milestones</Label>} actions={<span className="text-xs text-muted">active · elapsed</span>} />
      <div className="ms" data-dropped={m.status === "dropped"}>
        <Step title="Started coding" testId="ms-coding" {...coding} />
        <Seg s={cr} text={crText} />
        <Step title="First run" testId="ms-run" {...run} />
        <Seg s={rd} text={segText(rd, m.recording_from)} />
        <Step title="Done" testId="ms-done" {...done} />
      </div>
      {m.before_coding_s > 0 && !m.coding_at && !m.first_run_at && <span className="text-xs text-muted">{formatSpan(m.before_coding_s)} on this experiment before coding</span>}
      {text && <div className="sp-why">{text}</div>}
    </Card>
  );
}
