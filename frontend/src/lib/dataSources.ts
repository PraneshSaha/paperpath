import type { DataSources } from "./api";

/** Why the web search step is (or isn't) run by the provider it is. */
export type WebReason =
  | "chosen" // you picked the searcher in "Search with"
  | "self" // the routed provider searches itself
  | "fallback" // the routed provider can't search; another one does
  | "skipped" // nobody you added can search; the step is skipped
  | "unset"; // no provider is routed to the path builder

export interface WebPlan {
  /** "provider (model)" of who runs the search, or null when nobody does. */
  searcher: string | null;
  /** Who builds the path (the routed provider), or null when unset. */
  builder: string | null;
  skipped: boolean;
  chosen: boolean;
  reason: WebReason;
}

/** Who runs the path builder's web search, as structured data. */
export function webPlan(w: DataSources["web_search"]): WebPlan {
  const searcher = `${w.provider} (${w.model})`;
  const builder = w.routed || null;
  // Chosen without fallback means the routed provider could search itself, so it builds and searches.
  if (w.available && w.chosen)
    return { searcher, builder: w.fallback ? builder : searcher, skipped: false, chosen: true, reason: "chosen" };
  if (w.available && w.fallback) return { searcher, builder, skipped: false, chosen: false, reason: "fallback" };
  if (w.available) return { searcher, builder: builder ?? searcher, skipped: false, chosen: false, reason: "self" };
  if (builder) return { searcher: null, builder, skipped: true, chosen: false, reason: "skipped" };
  return { searcher: null, builder: null, skipped: false, chosen: false, reason: "unset" };
}

const PRIVACY = "Your topic goes to its search; nothing else does.";

/** One sentence on a web plan, for the Data sources page. */
export function formatWebPlan(p: WebPlan): string {
  switch (p.reason) {
    case "chosen":
      return p.builder && p.builder !== p.searcher
        ? `${p.searcher} runs the search, as you chose; ${p.builder} builds the path. ${PRIVACY}`
        : `${p.searcher} runs the search, as you chose. ${PRIVACY}`;
    case "fallback":
      return `${p.builder} builds the path but has no web search, so ${p.searcher} runs the search. ${PRIVACY}`;
    case "self":
      return `${p.searcher} can search the web. ${PRIVACY}`;
    case "skipped":
      return `${p.builder} has no web search, and no other provider you added has one, so this step is skipped. Providers with one: DeepSeek (deepseek-flash), Anthropic and OpenAI API keys.`;
    case "unset":
      return "No provider is set for the path builder yet.";
  }
}

/** One sentence on who runs the path builder's web search. */
export function webStatus(w: DataSources["web_search"]): string {
  return formatWebPlan(webPlan(w));
}
