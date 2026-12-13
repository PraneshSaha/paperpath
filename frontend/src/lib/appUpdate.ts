import { create } from "zustand";

/** The page's own code: the entry script Vite names by content hash, so a rebuild changes it. */
export function buildOf(doc: Document): string {
  return doc.querySelector<HTMLScriptElement>('script[type="module"][src]')?.getAttribute("src") ?? "";
}

/** Set once the server serves newer page code than this tab runs (after a restart with a new build): the
 *  tab keeps working on the new token, but its screens are the old ones until it reloads. */
export const useAppUpdate = create<{ stale: boolean }>(() => ({ stale: false }));

export function noteServedPage(served: Document, running: Document = document): void {
  const now = buildOf(served);
  if (now && buildOf(running) && now !== buildOf(running)) useAppUpdate.setState({ stale: true });
}
