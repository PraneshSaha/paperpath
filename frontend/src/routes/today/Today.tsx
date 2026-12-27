/** Today: streak, focus-point ring, 26-week heatmap, current path and what's due (docs/phases/M4.md §1.5). */
import { Link, useNavigate } from "@tanstack/react-router";
import { Flame, Snowflake } from "lucide-react";
import { useState } from "react";
import { MiniSpine } from "../../components/path/bits";
import { Button } from "../../components/ui/button";
import { Card, Label } from "../../components/ui/card";
import { EmptyState } from "../../components/ui/bits";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { heatColumns, ringDash, sparkPath, useToday, type Heatmap as HeatmapData, type Today as TodayData } from "../../lib/learn";
import { cn } from "../../lib/utils";
import { ResearchDayCard } from "./ResearchDay";
import { LearningSpeedCard } from "../../components/speed/LearningSpeedCard";

function FlameMark({ lit }: { lit: boolean }) {
  return (
    <svg width="38" height="44" viewBox="0 0 38 44" aria-hidden className={cn(!lit && "opacity-35 grayscale")}>
      <path d="M19 2c2 8 12 12 12 24a12 12 0 0 1-24 0c0-6 3-10 6-13 0 5 2 8 5 9-2-7 1-14 1-20z" fill="var(--flame)" />
      <path d="M19 22c1 4 6 6 6 12a6 6 0 0 1-12 0c0-3 2-5 3-6 0 2 1 3 2 4 0-4 1-7 1-10z" fill="var(--surface)" opacity=".55" />
    </svg>
  );
}

export function Ring({ value, goal }: { value: number; goal: number }) {
  const r = 46;
  const [on, c] = ringDash(value, goal, r);
  return (
    <svg width="120" height="120" viewBox="0 0 120 120" role="img" aria-label={`${value} of ${goal} focus points`} className="shrink-0">
      <circle cx="60" cy="60" r={r} fill="none" stroke="var(--surface-2)" strokeWidth="11" />
      <circle cx="60" cy="60" r={r} fill="none" stroke={value >= goal ? "var(--good)" : "var(--accent)"} strokeWidth="11" strokeLinecap="round" strokeDasharray={`${on} ${c}`} transform="rotate(-90 60 60)" />
      <text x="60" y="58" textAnchor="middle" fontSize="26" fontWeight="700" fill="var(--fg)" fontFamily="var(--f-ui)">
        {Math.round(value * 10) / 10}
      </text>
      <text x="60" y="78" textAnchor="middle" fontSize="12" fill="var(--muted)" fontFamily="var(--f-ui)">
        of {goal} pts
      </text>
    </svg>
  );
}

function Heatmap({ data }: { data: HeatmapData }) {
  const cols = heatColumns(data.days);
  return (
    <div className="heat" role="img" aria-label={`Focus points per day for the last 26 weeks; ${data.active_days} active days`}>
      {cols.map((col, i) => (
        <div key={i}>
          {col.map((d, j) =>
            d ? (
              <i key={j} data-l={String(d.level)} data-day={d.day} title={d.level === "f" ? `${d.day}: streak freeze used` : `${d.day}: ${d.points} of ${d.goal || "–"} pts`} />
            ) : (
              <i key={j} className="pad" />
            ),
          )}
        </div>
      ))}
    </div>
  );
}

function Sparkline({ values }: { values: number[] }) {
  const d = sparkPath(values, 120, 28);
  if (!d) return null;
  return (
    <svg width="120" height="28" viewBox="0 0 120 28" role="img" aria-label={`Goal trend ${values[0]} to ${values[values.length - 1]}`}>
      <path d={d} fill="none" stroke="var(--accent)" strokeWidth="1.6" />
    </svg>
  );
}

function longDate(day: string) {
  return new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
}

function headline(t: TodayData) {
  if (t.met) return `Goal met: ${t.points} points today. Anything more is a bonus.`;
  const now = t.path?.now;
  return `${t.to_go} points to go today.${now ? ` A short session on ${now.short} would cover most of it.` : ""}`;
}

function StreakCard({ t }: { t: TodayData }) {
  const s = t.streak;
  return (
    <Card data-testid="streak-card">
      <Label>Streak</Label>
      <div className="flex items-center gap-3.5">
        <FlameMark lit={s.current > 0} />
        <div>
          <div className="streak-big tabular-nums" data-testid="streak-current">
            {s.current}
          </div>
          <div className="text-xs text-muted">
            {s.current === 1 ? "day" : "days"} · longest {s.longest}
          </div>
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5 text-xs">
        <Pill>
          <Snowflake size={12} /> {s.freezes} {s.freezes === 1 ? "freeze" : "freezes"} banked
        </Pill>
        {s.next_freeze_in !== null && <Pill>next freeze in {s.next_freeze_in} met {s.next_freeze_in === 1 ? "day" : "days"}</Pill>}
        {s.next_freeze_in === null && <Pill>freezes full ({s.freeze_max})</Pill>}
      </div>
    </Card>
  );
}

function PointsCard({ t }: { t: TodayData }) {
  return (
    <Card data-testid="points-card">
      <Label>Today's focus points</Label>
      <div className="flex items-center gap-4">
        <Ring value={t.points} goal={t.goal} />
        <div className="ring-legend tabular-nums" data-testid="legend">
          {t.legend.map((l) => (
            <span key={l.kind} data-kind={l.kind}>
              <span className="text-muted">{l.label}</span>
              <b>{l.points === null ? "—" : l.points}</b>
            </span>
          ))}
        </div>
      </div>
      <details className="why" data-testid="why-goal">
        <summary className="cursor-pointer font-medium">Why is today's goal {t.goal}?</summary>
        <div className="mt-1.5 tabular-nums">{t.why_text}</div>
      </details>
    </Card>
  );
}

function HeatCard({ t }: { t: TodayData }) {
  const trend = t.heatmap.goal_trend.map((g) => g.goal);
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Label>Last 26 weeks</Label>
        <span className="text-xs text-muted">orange outline = freeze day</span>
      </div>
      <Heatmap data={t.heatmap} />
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted tabular-nums">
        <span>Avg {t.heatmap.avg_points} pts/day</span>
        {trend.length > 1 && (
          <>
            <span>·</span>
            <span>
              Goal trend {trend[0]} → {trend[trend.length - 1]}
            </span>
            <Sparkline values={trend} />
          </>
        )}
      </div>
    </Card>
  );
}

function PathCard({ t }: { t: TodayData }) {
  const p = t.path;
  if (!p)
    return (
      <EmptyState title="No active path" actions={<Button asChild variant="primary" size="sm"><Link to="/paths/new">New path</Link></Button>}>
        Build a path from a topic or your papers, finalise it, and your next paper shows up here.
      </EmptyState>
    );
  const n = p.now;
  return (
    <Card data-testid="path-card">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <Label>Current path</Label>
          <h2 className="mt-1">{p.title}</h2>
        </div>
        <Pill tone="acc">
          {p.done} / {p.total} papers
        </Pill>
      </div>
      <MiniSpine spine={p.spine.map((s) => s.status)} label={`${p.done} of ${p.total} papers done`} />
      <dl className="kv">
        <dt>Now reading</dt>
        <dd>
          {n ? (
            <>
              <b>{n.short}</b>
              {n.year ? ` (${n.year})` : ""}
              {n.page && n.pages ? ` · page ${n.page} of ${n.pages}` : ""}
              {` · ${n.notes} ${n.notes === 1 ? "note" : "notes"}, ${n.threads} ${n.threads === 1 ? "thread" : "threads"}`}
            </>
          ) : (
            "Every paper so far is done."
          )}
        </dd>
        <dt>Up next</dt>
        <dd>{p.up_next ?? "Nothing locked: the rest is open."}</dd>
        <dt>Concepts mastered</dt>
        <dd className="tabular-nums">
          {p.concepts.mastered} of {p.concepts.total}
        </dd>
      </dl>
      <div className="flex flex-wrap gap-1.5">
        {n && (
          <Button asChild variant="primary" size="sm">
            <Link to="/read/$paperId" params={{ paperId: String(n.paper_id) }} search={{ node: n.id }}>
              Continue reading
            </Link>
          </Button>
        )}
        {n?.quiz && n.quiz.status !== "none" && n.quiz.status !== "submitted" && (
          <Button asChild size="sm">
            <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId: p.id, nodeId: n.id }}>
              {n.quiz.status === "ready" ? "Take the quiz" : "Quiz"}
            </Link>
          </Button>
        )}
        <Button asChild size="sm">
          <Link to="/paths/$pathId" params={{ pathId: p.id }}>
            Open path
          </Link>
        </Button>
      </div>
    </Card>
  );
}

function DueCard({ t }: { t: TodayData }) {
  const nav = useNavigate();
  const [topic, setTopic] = useState("");
  return (
    <Card data-testid="due-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Label>Due today</Label>
        <Button asChild size="sm">
          <Link to="/review">Start review</Link>
        </Button>
      </div>
      <div className="flex flex-col gap-1.5 text-[13px]">
        <div className="flex items-center justify-between gap-2">
          <span>Spaced review cards</span>
          <b className="tabular-nums" data-testid="due-review">
            {t.due.review}
          </b>
        </div>
        {t.due.quizzes.map((q) => (
          <div key={q.quiz_id} className="flex flex-wrap items-center justify-between gap-2">
            <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId: q.path_id, nodeId: q.node_id }} className="text-accent hover:underline">
              {q.title} quiz
            </Link>
            <Pill tone={q.status === "failed" ? "bad" : q.status === "ready" ? "acc" : "neutral"}>
              {q.status === "ready" ? "ready · required" : q.status === "generating" ? "being written" : "couldn't be written"}
            </Pill>
          </div>
        ))}
        {t.due.retakes.map((r) => (
          <div key={r.node_id} className="flex flex-wrap items-center justify-between gap-2">
            <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId: r.path_id, nodeId: r.node_id }} className="text-accent hover:underline">
              {r.title}
            </Link>
            <Pill tone="warn">{r.status === "retake" ? "retake needed" : "needs review · retake offered"}</Pill>
          </div>
        ))}
      </div>
      <span className="label mt-1.5">Start a new path</span>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void nav({ to: "/paths/new", search: topic.trim() ? { topic: topic.trim() } : {} });
        }}
      >
        <input className="min-w-0 flex-1" value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="A topic, e.g. diffusion models" aria-label="New path topic" />
        <Button type="submit">Build</Button>
      </form>
      {t.other_paths.length > 0 && (
        <>
          <div className="mt-1.5 flex items-center justify-between">
            <span className="label">Other paths</span>
            <Link to="/paths" className="text-xs text-accent">
              All paths →
            </Link>
          </div>
          <div className="flex flex-col gap-1 text-[13px]">
            {t.other_paths.map((o) => (
              <div key={o.id} className="flex items-center justify-between gap-2">
                <Link to="/paths/$pathId" params={{ pathId: o.id }} className="min-w-0 truncate hover:underline">
                  {o.title}
                </Link>
                {o.status === "draft" ? <Pill>draft</Pill> : <span className="text-muted tabular-nums">{o.done} / {o.total}</span>}
              </div>
            ))}
          </div>
        </>
      )}
    </Card>
  );
}

export function Today() {
  const q = useToday();
  const t = q.data;
  return (
    <div className="wrap">
      <QueryState pending={q.isPending} error={q.error}>
        {t && (
          <>
            <header className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <h1>{longDate(t.day)}</h1>
                <p className="mt-1 text-muted" data-testid="today-sub">
                  {headline(t)}
                </p>
              </div>
              {t.path?.now && (
                <Button asChild variant="primary">
                  <Link to="/read/$paperId" params={{ paperId: String(t.path.now.paper_id) }} search={{ node: t.path.now.id }}>
                    <Flame size={15} /> Continue {t.path.now.short}
                    {t.path.now.page ? ` · p.${t.path.now.page}` : ""}
                  </Link>
                </Button>
              )}
            </header>
            <div className="g-home">
              <StreakCard t={t} />
              <PointsCard t={t} />
              <HeatCard t={t} />
            </div>
            <LearningSpeedCard />
            {t.research && <ResearchDayCard day={t.research} />}
            <div className="g-2">
              <PathCard t={t} />
              <DueCard t={t} />
            </div>
          </>
        )}
      </QueryState>
    </div>
  );
}
