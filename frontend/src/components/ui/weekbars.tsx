/** Done per week as bars (M15 §15.7.5): oldest first, the last is the current week. Zero weeks are a baseline
 * tick; in `lg` the current week is outlined dashed (it isn't over) and the axis says "12 weeks ago" … "this week". */
export function WeekBars({ values, size = "lg", label }: { values: number[]; size?: "lg" | "sm"; label: string }) {
  const h = size === "lg" ? 44 : 16;
  const max = Math.max(2, ...values);
  const bars = (
    <span className="wk" data-size={size} role="img" aria-label={label}>
      {values.map((v, i) => (
        <i key={i} data-zero={v === 0} data-cur={size === "lg" && i === values.length - 1} style={{ height: `${Math.round((h * v) / max)}px` }} title={`${v} done`} />
      ))}
    </span>
  );
  if (size === "sm") return bars;
  return (
    <div className="flex flex-col gap-1">
      {bars}
      <div className="wk-axis" aria-hidden>
        <span>{values.length} weeks ago</span>
        <span>this week</span>
      </div>
    </div>
  );
}
