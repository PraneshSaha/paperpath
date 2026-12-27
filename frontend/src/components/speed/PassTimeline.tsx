/** Time on one paper (M15 §15.1.6): the passes page's total line and the timeline card. A day axis from the
 * first activity; one row per pass with a bar from its first minute to Mark done (in progress: to now,
 * dashed), labelled with active and elapsed time. */
import { formatSpan, type PaperTime, type PassTime } from "../../lib/speed";

const DAY = 86400_000;

/** "4.7 h active · 6.7 days so far", or "Done in 12.1 h active · 9.4 days"; partial passes named. */
export function paperTimeLine(t: PaperTime): string {
  const el = t.elapsed_s != null ? ` · ${formatSpan(t.elapsed_s, "elapsed")}` : "";
  const head = t.state === "done" ? `Done in ${formatSpan(t.active_s)} active${el}` : `${formatSpan(t.active_s)} active${el} so far`;
  const partial = t.passes.filter((q) => q.partial).map((q) => `pass ${q.n}`);
  return partial.length ? `${head} · ${partial.join(", ")} reading only` : head;
}

function label(q: PassTime): string {
  if (!q.recorded) return "no time recorded";
  const el = q.elapsed_s != null ? ` · ${formatSpan(q.elapsed_s, "elapsed")}` : "";
  return `${formatSpan(q.active_s)}${q.partial ? " (reading only)" : ""}${el}`;
}

export function PassTimeline({ time, now = Date.now() }: { time: PaperTime; now?: number }) {
  const starts = time.passes.filter((q) => q.started_at).map((q) => Date.parse(q.started_at!));
  const t0 = time.first_at ? Date.parse(time.first_at) : starts.length ? Math.min(...starts) : now;
  const day0 = new Date(t0);
  day0.setHours(0, 0, 0, 0);
  const end = time.state === "done" && time.done_at ? Date.parse(time.done_at) : now;
  const days = Math.max(1, Math.ceil((end - day0.getTime()) / DAY));
  const span = days * DAY;
  const pct = (ms: number) => `${Math.min(100, Math.max(0, ((ms - day0.getTime()) / span) * 100)).toFixed(2)}%`;
  const width = (a: number, b: number) => `${Math.max(0, ((b - a) / span) * 100).toFixed(2)}%`;
  const step = days > 8 ? 2 : 1;
  const ticks: number[] = [];
  for (let d = 0; d <= days; d += step) ticks.push(day0.getTime() + d * DAY);
  const partial = time.passes.some((q) => q.partial);
  return (
    <details className="card flex flex-col gap-3" open data-testid="pass-timeline">
      <summary>
        <span className="label">Time on this paper</span>
        <span className="text-xs text-muted">active · elapsed</span>
      </summary>
      <div className="sp-tl">
        <span />
        <div className="sp-axis" aria-hidden>
          {ticks.map((t) => (
            <span key={t} style={{ left: pct(t) }}>
              {new Date(t).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}
            </span>
          ))}
        </div>
        {time.passes.map((q) => {
          const s = q.started_at ? Date.parse(q.started_at) : null;
          const right = s != null && (s - day0.getTime()) / span > 0.6;
          return [
            <span key={`l${q.n}`}>Pass {q.n}</span>,
            <div key={`t${q.n}`} className="sp-track" style={{ ["--day" as string]: `${(100 / days).toFixed(3)}%` }} data-testid={`tl-${q.n}`} data-state={q.state}>
              {q.state === "done" && s != null && q.done_at ? (
                <>
                  <i className={`sp-tbar sp-p${q.n} ${q.partial ? "sp-hatch" : ""}`} style={{ left: pct(s), width: width(s, Date.parse(q.done_at)) }} />
                  <span className="sp-tlab" style={right ? { right: 0 } : { left: pct(s) }}>
                    {label(q)}
                  </span>
                </>
              ) : q.state === "done" ? (
                <span className="sp-tlab" style={{ left: 0, top: 8 }}>
                  done · no time recorded
                </span>
              ) : q.state === "current" && s != null ? (
                <>
                  <i className="sp-tbar sp-cur" style={{ left: pct(s), width: width(s, now) }} />
                  <span className="sp-tlab" style={{ right: 0 }}>
                    {formatSpan(q.active_s)} so far · in progress
                  </span>
                </>
              ) : (
                <span className="sp-tlab" style={{ left: 0, top: 8 }}>
                  {q.state === "current" ? "in progress · no time yet" : "not started"}
                </span>
              )}
            </div>,
          ];
        })}
      </div>
      <div className="sp-why">
        Active time counts while the tab is visible and focused and you did something in the last minute (the reader's rule), on any page about this paper: the reader, this page, its discussions and, from pass 4, its experiments. Elapsed runs from a pass's first minute to Mark done.
        {partial && " A pass marked reading only was answered here before this page was timed, so it shows reading time only and stays out of medians."}
      </div>
    </details>
  );
}
