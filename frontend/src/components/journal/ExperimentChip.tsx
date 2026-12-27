/** An experiment as a chip (M15 §15.7.5): its stored status as the tone (done good, running accent, planned
 * neutral, dropped neutral and struck through). A link to the experiment unless `static`. */
import { Link } from "@tanstack/react-router";
import type { ExperimentState } from "../../lib/speed";
import { Pill, type Tone } from "../ui/pill";

export const EXPERIMENT_TONE: Record<ExperimentState, Tone> = { done: "good", running: "acc", planned: "neutral", dropped: "neutral" };

export function ExperimentChip({ id, title, state, note, asStatic }: { id: string; title: string; state: ExperimentState; note?: string; asStatic?: boolean }) {
  const words = `${title} · ${note ?? state}`;
  const pill = (
    <Pill tone={EXPERIMENT_TONE[state]} className={state === "dropped" ? "line-through" : undefined} title={`${title}: ${note ?? state}`} data-testid={`xp-chip-${id}`}>
      <span className="max-w-[220px] truncate">{words}</span>
    </Pill>
  );
  if (asStatic) return pill;
  return (
    <Link to="/journal/$expId" params={{ expId: id }} className="no-underline hover:opacity-80">
      {pill}
    </Link>
  );
}
