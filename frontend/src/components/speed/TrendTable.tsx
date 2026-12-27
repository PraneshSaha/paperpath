/** The trend rows of the Learning speed card (M15 §15.1.5), for passes and for experiment segments alike:
 * under 3 values each value and no average; 3 the median; 4 or more "first 3 → latest 3" (green when the
 * latest is faster, plain otherwise: slower isn't a fault). The server decides which values count. */
import type { ReactNode } from "react";
import { formatSpan, measureOf, type Measure, type Trend, type TrendValue } from "../../lib/speed";
import { cn } from "../../lib/utils";

export interface TrendEntry {
  key: string;
  short: string;
  /** a value that counts (from the server's trend) */
  value?: TrendValue;
  /** left out: a few words, and why */
  out?: { label: string; why: string };
}
export interface TrendRow {
  key: string;
  label: ReactNode;
  trend: Trend;
  entries: TrendEntry[];
}

function Summary({ t, m, noun }: { t: Trend; m: Measure; noun: string }) {
  if (t.first3 && t.latest3) {
    const a = measureOf(m, t.first3);
    const b = measureOf(m, t.latest3);
    return (
      <>
        {formatSpan(a, m)} → <span className={cn(b < a && "sp-faster")}>{formatSpan(b, m)}</span>
        <div className="text-xs text-muted">first 3 → latest 3</div>
      </>
    );
  }
  if (t.median)
    return (
      <>
        median {formatSpan(measureOf(m, t.median), m)}
        <div className="text-xs text-muted">3 {noun}</div>
      </>
    );
  return (
    <>
      <span className="text-muted">
        {t.n} of 3 {noun}
      </span>
      <div className="text-xs text-muted">no median yet</div>
    </>
  );
}

function Dots({ t, m }: { t: Trend; m: Measure }) {
  if (t.n < 3) return null;
  const vals = t.values.map((v) => measureOf(m, v));
  const max = Math.max(1, ...vals);
  return (
    <span className="sp-dots" aria-hidden>
      {vals.map((v, i) => (
        <i key={i} style={{ height: `${Math.max(3, Math.round((16 * v) / max))}px` }} />
      ))}
    </span>
  );
}

export function TrendTable({ head, rows, measure, noun, testId }: { head: string; rows: TrendRow[]; measure: Measure; noun: string; testId?: string }) {
  return (
    <div className="sp-scroll">
      <table className="sp-trend" data-testid={testId}>
        <thead>
          <tr>
            <th>{head}</th>
            <th>Typical</th>
            <th>Each {noun === "papers" ? "paper" : "experiment"}</th>
            <th aria-label="Trend" />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} data-testid={`trend-${r.key}`}>
              <td className="whitespace-nowrap">{r.label}</td>
              <td className="sp-sum">
                <Summary t={r.trend} m={measure} noun={noun} />
              </td>
              <td>
                <div className="sp-vals">
                  {r.entries.map((e) =>
                    e.value ? (
                      <span key={e.key}>
                        {e.short} <b>{formatSpan(measureOf(measure, e.value), measure)}</b>
                      </span>
                    ) : e.out ? (
                      <span key={e.key} className="sp-out" title={e.out.why}>
                        {e.short} {e.out.label}
                      </span>
                    ) : null,
                  )}
                </div>
              </td>
              <td>
                <Dots t={r.trend} m={measure} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
