/** /research's search (M11, M12, M17): the view, the question open in its drawer (`answers=1`: its Possible
 * answers), and the experiment graph narrowed to one family (`graph=<exp id>`, `scope=line` for its line). */
export interface ResearchSearch {
  view?: "journal" | "discussions";
  item?: string;
  answers?: 1;
  graph?: string;
  scope?: "line";
}

export function researchSearch(s: Record<string, unknown>): ResearchSearch {
  return {
    ...(s.view === "journal" || s.view === "discussions" ? { view: s.view } : {}),
    ...(typeof s.item === "string" && s.item ? { item: s.item.slice(0, 40) } : {}),
    ...(String(s.answers) === "1" ? { answers: 1 as const } : {}),
    ...(typeof s.graph === "string" && /^exp-[0-9a-f]{12}$/.test(s.graph) ? { graph: s.graph } : {}),
    ...(s.scope === "line" && typeof s.graph === "string" && /^exp-[0-9a-f]{12}$/.test(s.graph) ? { scope: "line" as const } : {}),
  };
}
