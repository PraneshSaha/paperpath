/** A run's or a finding's metrics (M11-3): name and value, monospace, in the order the run wrote them. The one
 * display for metrics wherever they appear (findings, the experiment's runs, journal run entries). */
import { cn } from "../../lib/utils";

export const metricValue = (v: number) => (Number.isInteger(v) ? String(v) : Math.abs(v) >= 1e4 || Math.abs(v) < 1e-3 ? v.toExponential(3) : String(+v.toPrecision(4)));

export function MetricList({ metrics, className }: { metrics: Record<string, number> | null | undefined; className?: string }) {
  const kv = Object.entries(metrics ?? {});
  if (!kv.length) return null;
  return (
    <span className={cn("flex flex-wrap gap-x-3 gap-y-0.5 font-mono text-[12px] text-muted", className)} data-testid="metrics">
      {kv.map(([k, v]) => (
        <span key={k} className="min-w-0 break-all">
          {k} <b className="font-medium text-fg">{metricValue(v)}</b>
        </span>
      ))}
    </span>
  );
}

/** Pick which of a run's metrics a finding cites (all, to start with). */
export function MetricPicker({ metrics, value, onChange }: { metrics: Record<string, number>; value: string[]; onChange: (keys: string[]) => void }) {
  return (
    <ul aria-label="Metrics to cite" className="m-0 flex list-none flex-wrap gap-x-3 gap-y-1 p-0" data-testid="metric-picker">
      {Object.entries(metrics).map(([k, v]) => (
        <li key={k}>
          <label className="flex items-center gap-1.5 font-mono text-[12px]">
            <input type="checkbox" checked={value.includes(k)} onChange={() => onChange(value.includes(k) ? value.filter((x) => x !== k) : [...value, k])} />
            {k} <b className="font-medium">{metricValue(v)}</b>
          </label>
        </li>
      ))}
    </ul>
  );
}
