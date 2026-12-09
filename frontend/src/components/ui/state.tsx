import type { ReactNode } from "react";
import { ErrorText } from "./field";

/** Loading / error gate for a query. Renders children only when data is ready. */
export function QueryState({ pending, error, children }: { pending: boolean; error: unknown; children: ReactNode }) {
  if (pending) return <p className="text-muted">Loading…</p>;
  if (error) return <ErrorText error={error} />;
  return <>{children}</>;
}
