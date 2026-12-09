import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/** Page frame: title, optional subtitle and badges, then content with the standard 20px rhythm. */
export function Page({ title, subtitle, badges, narrow, children }: { title: string; subtitle?: ReactNode; badges?: ReactNode; narrow?: boolean; children: ReactNode }) {
  return (
    <div className={cn("wrap", narrow && "max-w-[960px]")}>
      <header className="flex flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <h1>{title}</h1>
          {badges}
        </div>
        {subtitle && <p className="text-muted">{subtitle}</p>}
      </header>
      {children}
    </div>
  );
}
