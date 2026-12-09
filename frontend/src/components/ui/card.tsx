import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "../../lib/utils";

/** The one surface container. `dashed` = placeholder/empty; `tight` = list rows. */
export function Card({ dashed, tight, className, ...props }: HTMLAttributes<HTMLDivElement> & { dashed?: boolean; tight?: boolean }) {
  return <div className={cn("card flex flex-col gap-3", dashed && "border-dashed", tight && "gap-1 py-2.5", className)} {...props} />;
}

/** Card title row: heading + pills on the left, actions on the right; wraps on narrow screens. */
export function CardHeader({ title, badges, actions }: { title: ReactNode; badges?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {title}
        {badges}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-1.5">{actions}</div>}
    </div>
  );
}

/** Small uppercase section label inside a card. */
export function Label({ children }: { children: ReactNode }) {
  return <span className="label">{children}</span>;
}
