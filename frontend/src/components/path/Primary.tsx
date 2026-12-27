/** Primary papers (docs/phases/M7.md §7.1): PaperPath suggests a topic path's landmarks, the learner decides.
 * One control everywhere (path list, detail card, reader header, wide passes view) and the five pass dots. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Star } from "lucide-react";
import { passes, type PassDot, type PrimaryState } from "../../lib/passes";
import { cn } from "../../lib/utils";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";
import { Pill } from "../ui/pill";

const DOT_LABEL: Record<PassDot, string> = { done: "done", started: "started", open: "not started" };

/** Five dots, one per pass: done (green), started (accent outline), not started (grey ring). */
export function PassDots({ strip, className }: { strip: PassDot[]; className?: string }) {
  return (
    <span className={cn("pdots", className)} role="img" aria-label={`Passes: ${strip.map((s, i) => `${i + 1} ${DOT_LABEL[s]}`).join(", ")}`}>
      {strip.map((s, i) => (
        <i key={i} data-s={s} />
      ))}
    </span>
  );
}

/** Mark, unmark, dismiss or clear, then refresh the path and any open passes. */
export function usePrimary(pathId: string) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  return useMutation({
    mutationFn: ({ paperId, value }: { paperId: number; value: boolean | null }) => passes.setPrimary(pathId, paperId, value),
    onSuccess: ({ state }, { value }) => {
      void qc.invalidateQueries({ queryKey: ["path", pathId] });
      void qc.invalidateQueries({ queryKey: ["passes"] });
      void qc.invalidateQueries({ queryKey: ["comparison", pathId] });
      toast(
        value === null
          ? "Back to PaperPath's suggestion"
          : state === "primary"
            ? "Marked primary: read it in five passes"
            : state === "dismissed"
              ? "Suggestion dismissed"
              : "No longer primary. Your answers are kept",
      );
    },
  });
}

export function useAcceptAll(pathId: string) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  return useMutation({
    mutationFn: () => passes.acceptAll(pathId),
    onSuccess: ({ marked }) => {
      void qc.invalidateQueries({ queryKey: ["path", pathId] });
      void qc.invalidateQueries({ queryKey: ["passes"] });
      toast(`Marked ${marked.length} paper${marked.length === 1 ? "" : "s"} primary`);
    },
  });
}

/**
 * The primary control for one paper on one path.
 * - suggested: a "Suggested" pill, Mark primary, Dismiss
 * - primary: a pressed "Primary" toggle (click to unmark)
 * - none / dismissed: "Mark primary"
 * `full` adds "Clear my choice" where there is a choice to clear.
 */
export function PrimaryControl({ pathId, paperId, state, full }: { pathId: string; paperId: number; state: PrimaryState; full?: boolean }) {
  // one line everywhere (the mock): the list column grows rather than stacking the buttons
  const m = usePrimary(pathId);
  const set = (value: boolean | null) => m.mutate({ paperId, value });
  const stop = (e: React.MouseEvent) => e.stopPropagation(); // rows select on click
  return (
    <span className={cn("inline-flex items-center gap-1.5", full ? "flex-wrap" : "flex-nowrap whitespace-nowrap")} onClick={stop} data-testid="primary-control" data-state={state}>
      {state === "suggested" ? (
        <>
          <Pill className="pill-sugg" title="Suggested by PaperPath: a landmark this path is built around">
            Suggested
          </Pill>
          <Button size="sm" onClick={() => set(true)} disabled={m.isPending}>
            <Star size={14} strokeWidth={1.7} /> Mark primary
          </Button>
          <Button size="sm" variant="ghost" onClick={() => set(false)} disabled={m.isPending} title="Hide this suggestion. It stays hidden after rebuilds.">
            Dismiss
          </Button>
        </>
      ) : (
        <Button
          size="sm"
          className={cn(state === "primary" && "primary-on")}
          aria-pressed={state === "primary"}
          onClick={() => set(state !== "primary")}
          disabled={m.isPending}
          title={state === "primary" ? "Primary: read in five passes. Click to unmark (your answers are kept)." : "Primary papers are read in five passes"}
        >
          <Star size={14} strokeWidth={1.7} fill={state === "primary" ? "currentColor" : "none"} /> {state === "primary" ? "Primary" : "Mark primary"}
        </Button>
      )}
      {full && state === "dismissed" && (
        <Button size="sm" variant="ghost" onClick={() => set(null)} disabled={m.isPending}>
          Clear my choice
        </Button>
      )}
      <ErrorText error={m.error} />
    </span>
  );
}

/** One sentence under the control in the detail card: why it's suggested, or what primary means. */
export function primaryNote(state: PrimaryState, anchor: boolean): string {
  switch (state) {
    case "suggested":
      return "Suggested by PaperPath: a landmark this path is built around. Mark it primary to read it in five passes.";
    case "primary":
      return `${anchor ? "You accepted PaperPath's suggestion." : "You marked this primary."} Read it in five passes: claim, mechanism, challenge, one core mechanism in code, critique. Your answers stay with the paper, even if the path is rebuilt.`;
    case "dismissed":
      return "You dismissed PaperPath's suggestion. It stays dismissed after rebuilds; “Clear my choice” brings it back.";
    default:
      return "Mark it primary if it matters for your direction: primary papers are read in five passes.";
  }
}
