import type { ExperimentStatus } from "../../lib/journal";
import type { Tone } from "../ui/pill";

/** An experiment status's pill tone (Research's cards, the graph's outline). */
export const STATUS_TONE: Record<ExperimentStatus, Tone> = { planned: "neutral", running: "acc", done: "good", dropped: "warn" };
