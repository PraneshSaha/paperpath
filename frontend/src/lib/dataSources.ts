import type { DataSources } from "./api";

/** One sentence on who runs the path builder's web search. */
export function webStatus(w: DataSources["web_search"]): string {
  const who = `${w.provider} (${w.model})`;
  if (w.available && w.chosen)
    return w.fallback
      ? `${who} runs the search, as you chose; ${w.routed} builds the path. Your topic goes to its search; nothing else does.`
      : `${who} runs the search, as you chose. Your topic goes to its search; nothing else does.`;
  if (w.available && w.fallback)
    return `${w.routed} builds the path but has no web search, so ${who} runs the search. Your topic goes to its search; nothing else does.`;
  if (w.available) return `${who} can search the web. Your topic goes to its search; nothing else does.`;
  if (w.routed)
    return `${w.routed} has no web search, and no other provider you added has one, so this step is skipped. Providers with one: DeepSeek (deepseek-flash), Anthropic and OpenAI API keys.`;
  return "No provider is set for the path builder yet.";
}
