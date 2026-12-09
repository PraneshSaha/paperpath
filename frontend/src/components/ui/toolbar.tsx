import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/** A row of controls. Always `items-center`: buttons, selects and pills share heights, so they line up. */
export function Toolbar({ children, end, className }: { children: ReactNode; end?: boolean; className?: string }) {
  return <div className={cn("flex flex-wrap items-center gap-2", end && "justify-end", className)}>{children}</div>;
}
