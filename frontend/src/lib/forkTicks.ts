/** A fork's ticks per parent (docs/phases/M17.md §17.1.2) as include/exclude rules: a ticked folder is one
 * include, an unticked file under it one exclude, so an unopened folder needn't be loaded. For each path the
 * deepest rule that is it or one of its folders decides ("" is the whole folder). */
export type Rules = Record<string, boolean>;
export type Tick = "on" | "off" | "some";

const parentsOf = (path: string): string[] => {
  const parts = path ? path.split("/") : [];
  return Array.from({ length: parts.length }, (_, i) => parts.slice(0, i).join("/"));
};
const under = (path: string, of: string) => of === "" || path.startsWith(of + "/");

/** Whether `path` is picked by its own rule or its nearest folder's. */
export function effective(rules: Rules, path: string): boolean {
  if (path in rules) return rules[path];
  const ps = parentsOf(path);
  for (let i = ps.length - 1; i >= 0; i--) if (ps[i] in rules) return rules[ps[i]];
  return false;
}

/** A row's checkbox: a folder is "some" when a rule below it disagrees with it. */
export function tickState(rules: Rules, path: string, isDir: boolean): Tick {
  const on = effective(rules, path);
  if (isDir && Object.entries(rules).some(([k, v]) => k !== path && under(k, path) && v !== on)) return "some";
  return on ? "on" : "off";
}

/** Tick or untick a row: rules below it go, and its own rule stays only where it differs from its folder's. */
export function toggle(rules: Rules, path: string, isDir: boolean): Rules {
  const next = tickState(rules, path, isDir) !== "on";
  const out: Rules = {};
  for (const [k, v] of Object.entries(rules)) if (k !== path && !(isDir && under(k, path))) out[k] = v;
  if (effective(out, path) !== next) out[path] = next;
  return out;
}

/** The request's lists. */
export function toRequest(rules: Rules): { include: string[]; exclude: string[] } {
  const ks = Object.keys(rules).sort();
  return { include: ks.filter((k) => rules[k]), exclude: ks.filter((k) => !rules[k]) };
}

/** "Fork…" from a page: everything (requirements.txt is merged, never ticked). */
export const ALL: Rules = { "": true };
