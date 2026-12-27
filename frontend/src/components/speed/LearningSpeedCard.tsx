/** Today's Learning speed card (docs/phases/M15.md §15.1.6, §15.6.3, §15.7.4): the pass you're on, a trend row
 * per pass and end to end, each primary paper as a bar of active time per pass, the Experiments section and
 * experiments done per path. One Active / Elapsed toggle covers every number. */
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { formatSpan, measureOf, shortDate, useLearningSpeed, type LearningSpeed, type Measure, type SegmentName, type SpeedExperiment, type SpeedPaper } from "../../lib/speed";
import { EmptyState, Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Card, CardHeader, Label } from "../ui/card";
import { Pill } from "../ui/pill";
import { WeekBars } from "../ui/weekbars";
import { ExperimentChip } from "../journal/ExperimentChip";
import { TrendTable, type TrendEntry, type TrendRow } from "./TrendTable";

const SHOWN = 5;
export const SEGMENT_LABEL: Record<SegmentName, string> = { coding_run: "Coding → first run", run_done: "First run → done", total: "Total" };

/** A long experiment title cut for the value lists (the chip and the page show it whole). */
export const clip = (t: string, n = 28) => (t.length > n ? `${t.slice(0, n - 1).trimEnd()}…` : t);

export function LearningSpeedCard() {
  const q = useLearningSpeed();
  const [measure, setMeasure] = useState<Measure>("active");
  const d = q.data;
  if (!d) return null;
  if (!d.papers.length)
    return (
      <div data-testid="learning-speed">
        <EmptyState title="No timings yet">Once you start a primary paper's passes, the time each pass takes shows here.</EmptyState>
      </div>
    );
  return (
    <Card data-testid="learning-speed">
      <CardHeader
        title={<Label>Learning speed</Label>}
        actions={
          <Segmented
            label="Measure"
            value={measure}
            onChange={setMeasure}
            options={[
              { value: "active", label: "Active hours" },
              { value: "elapsed", label: "Elapsed days" },
            ]}
          />
        }
      />
      <NowLine d={d} />
      <TrendTable head="Pass" noun="papers" measure={measure} rows={passRows(d, measure)} testId="pass-trend" />
      <FewNote d={d} />
      <PaperBars papers={d.papers} />
      {d.experiments.items.length > 0 && <ExperimentsSection d={d} measure={measure} />}
      {d.experiments.paths.rows.length > 0 && <PerPath d={d} />}
    </Card>
  );
}

function NowLine({ d }: { d: LearningSpeed }) {
  const cur = d.current[0];
  if (!cur) return null;
  const p = d.papers.find((x) => x.paper_id === cur.paper_id);
  if (!p) return null;
  const more = d.current.length - 1;
  return (
    <div className="sp-now" data-testid="speed-now">
      <Label>In progress</Label>
      <b>
        <span title={p.title}>{clip(p.short, 48)}</span> · Pass {cur.pass}
      </b>
      <span className="tabular-nums">{formatSpan(cur.active_s)} active</span>
      {cur.started_at && <span className="text-muted">since {shortDate(cur.started_at, true)}</span>}
      <span className="text-muted">
        · paper so far {formatSpan(p.active_s)}
        {p.elapsed_s != null ? ` · ${formatSpan(p.elapsed_s, "elapsed")}` : ""}
      </span>
      {more > 0 && <Pill tone="acc">+{more} more</Pill>}
    </div>
  );
}

function passRows(d: LearningSpeed, m: Measure): TrendRow[] {
  const byId = new Map(d.papers.map((p) => [p.paper_id, p]));
  return d.trend.map((t) => {
    const counted = new Set(t.values.map((v) => v.paper_id));
    const entries: TrendEntry[] = t.values.map((v) => ({ key: String(v.paper_id), short: clip(byId.get(v.paper_id!)?.short ?? ""), value: v }));
    for (const p of d.papers) {
      if (counted.has(p.paper_id)) continue;
      const out = t.pass === "e2e" ? e2eOut(p, m) : passOut(p, t.pass, m);
      if (out) entries.push({ key: String(p.paper_id), short: clip(p.short), out });
    }
    return { key: String(t.pass), label: t.pass === "e2e" ? <b>End to end</b> : `Pass ${t.pass}`, trend: t, entries };
  });
}

function passOut(p: SpeedPaper, n: number, m: Measure): TrendEntry["out"] {
  const q = p.passes[n - 1];
  if (q.state === "current") return { label: "in progress", why: "Still in progress: never in a median until Mark done" };
  if (q.state !== "done") return undefined;
  if (!q.recorded) return { label: "no time recorded", why: "Done before any time was recorded" };
  if (q.partial) return { label: `${formatSpan(measureOf(m, { active_s: q.active_s, elapsed_s: q.elapsed_s ?? 0 }), m)} reading only`, why: "Reading only: its answers were written in the wide view before it was timed" };
  return undefined;
}

function e2eOut(p: SpeedPaper, m: Measure): TrendEntry["out"] {
  if (p.state !== "done") return { label: "in progress", why: "Still in progress" };
  if (p.passes.some((q) => !q.recorded)) return { label: "no time recorded", why: "A pass has no time recorded, so the paper stays out of the median" };
  const v = formatSpan(measureOf(m, { active_s: p.active_s, elapsed_s: p.elapsed_s ?? 0 }), m);
  return { label: `${v} reading only`, why: "Has a reading-only pass, so it stays out of the median" };
}

function FewNote({ d }: { d: LearningSpeed }) {
  const most = Math.max(0, ...d.trend.filter((t) => t.pass !== "e2e").map((t) => t.n));
  const partial = d.papers.flatMap((p) => p.passes.filter((q) => q.partial).map((q) => ({ p, q })));
  if (most >= 3 && !partial.length) return null;
  const finished = d.papers.filter((p) => p.passes.some((q) => q.state === "done")).length;
  return (
    <div className="sp-why" data-testid="speed-few">
      {most < 3 && `Medians start at 3 papers that have finished a pass. So far: ${finished}. `}
      {partial.map(({ p, q }) => `${clip(p.short)} pass ${q.n}'s ${formatSpan(q.active_s)} is reading only: its answers were written in the wide view, which wasn't timed before this change. `)}
    </div>
  );
}

function PaperBars({ papers }: { papers: SpeedPaper[] }) {
  const navigate = useNavigate();
  const [all, setAll] = useState(false);
  const max = Math.max(1, ...papers.map((p) => p.active_s));
  const shown = all ? papers : papers.slice(0, SHOWN);
  return (
    <>
      <CardHeader
        title={<Label>Primary papers · active time per pass</Label>}
        actions={
          <span className="sp-legend" aria-hidden>
            {[1, 2, 3, 4, 5].map((n) => (
              <span key={n}>
                <i className={`sp-p${n}`} />
                {n}
              </span>
            ))}
            <span>
              <i className="sp-p3 sp-hatch" />
              in progress / reading only
            </span>
          </span>
        }
      />
      <div className="sp-bars" data-testid="speed-bars">
        {shown.map((p) => (
          <button
            key={p.paper_id}
            type="button"
            className="sp-row"
            onClick={() => void navigate({ to: "/read/$paperId/passes", params: { paperId: String(p.paper_id) } })}
            aria-label={`${p.title}: ${formatSpan(p.active_s)} active${p.current_pass ? `, on pass ${p.current_pass}` : ", done"}`}
          >
            <span className="sp-t" title={p.title}>
              <span className="sp-tt">{p.short}</span>
              {p.current_pass ? <Pill tone="acc">pass {p.current_pass}</Pill> : <Pill tone="good">done</Pill>}
            </span>
            <span className="sp-stack" aria-hidden>
              {p.passes
                .filter((q) => q.active_s > 0)
                .map((q) => (
                  <i key={q.n} className={`sp-p${q.n} ${q.state === "current" || q.partial ? "sp-hatch" : ""}`} style={{ width: `${((q.active_s / max) * 100).toFixed(2)}%` }} title={`Pass ${q.n}: ${formatSpan(q.active_s)}${q.state === "current" ? " so far" : ""}${q.partial ? " (reading only)" : ""}`} />
                ))}
            </span>
            <span className="text-right text-xs tabular-nums text-muted">{formatSpan(p.active_s)}</span>
          </button>
        ))}
      </div>
      {papers.length > SHOWN && (
        <Button size="sm" variant="ghost" className="self-start" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${papers.length}`}
        </Button>
      )}
    </>
  );
}

function segOut(x: SpeedExperiment, i: number): TrendEntry["out"] {
  const s = x.segments[i];
  if (x.status === "dropped") return { label: "dropped", why: "Dropped: left out of every trend" };
  if (s.open) return { label: "in progress", why: "Still open" };
  if (s.approx) return { label: "edited outside the app", why: "Started coding was found when the code first ran, so its time is approximate" };
  if (s.elapsed_s == null && x.not_recorded.length && (i !== 1 || x.not_recorded.includes("done"))) return { label: "not recorded", why: "A milestone wasn't recorded (before this was timed)" };
  if (s.partial && s.elapsed_s != null) return { label: "before recording", why: "Started before every page was timed, so its active time isn't whole" };
  return undefined;
}

function ExperimentsSection({ d, measure }: { d: LearningSpeed; measure: Measure }) {
  const items = d.experiments.items;
  const byId = new Map(items.map((x) => [x.id, x]));
  const rows: TrendRow[] = d.experiments.trend.map((t, i) => {
    const counted = new Set(t.values.map((v) => v.experiment_id));
    const entries: TrendEntry[] = t.values.map((v) => ({ key: v.experiment_id!, short: clip(byId.get(v.experiment_id!)?.title ?? ""), value: v }));
    for (const x of items) {
      if (counted.has(x.id)) continue;
      const out = segOut(x, i);
      if (out) entries.push({ key: x.id, short: clip(x.title), out });
    }
    return { key: t.segment, label: t.segment === "total" ? <b>Total</b> : SEGMENT_LABEL[t.segment], trend: t, entries };
  });
  return (
    <>
      <Label>Experiments · started coding → first run → done</Label>
      <TrendTable head="Segment" noun="experiments" measure={measure} rows={rows} testId="exp-trend" />
      <div className="flex flex-wrap gap-1.5" data-testid="exp-legend">
        {items.map((x) => (
          <ExperimentChip key={x.id} id={x.id} title={clip(x.title)} state={x.status} />
        ))}
      </div>
    </>
  );
}

function PerPath({ d }: { d: LearningSpeed }) {
  const p = d.experiments.paths;
  return (
    <>
      <CardHeader title={<Label>Experiments done · per path</Label>} actions={<span className="text-xs text-muted">{p.total_done} done in all</span>} />
      <div data-testid="exp-per-path">
        <div className="xp-tab" data-head="">
          <span>Path</span>
          <span className="xp-n">Done</span>
          <span className="xp-n">Running</span>
          <span className="xp-n">Papers</span>
          <span className="xp-sp">Last 12 weeks</span>
        </div>
        {p.rows.map((r) => (
          <div key={r.path_id ?? "none"} className="xp-tab" data-testid={`xp-row-${r.path_id ?? "none"}`}>
            {r.path_id ? (
              <Link to="/paths/$pathId" params={{ pathId: r.path_id }} className="xp-t hover:underline" title={r.title}>
                {r.title}
              </Link>
            ) : (
              <span className="xp-t text-muted">{r.title}</span>
            )}
            <span className="xp-n">
              <b>{r.done}</b>
            </span>
            <span className="xp-n">{r.running}</span>
            <span className="xp-n text-muted">{r.total_papers != null ? `${r.papers_with}/${r.total_papers}` : ""}</span>
            <span className="xp-sp">{r.done ? <WeekBars size="sm" values={r.weeks} label={`${r.title}: done per week, last 12 weeks`} /> : <span className="text-xs text-muted">none done yet</span>}</span>
          </div>
        ))}
      </div>
    </>
  );
}
