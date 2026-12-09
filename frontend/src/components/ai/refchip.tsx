import { BookOpen, FileText, Lightbulb } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

const ICONS = { section: FileText, paper: BookOpen, concept: Lightbulb } as const;

/**
 * A "read this" chip under an answer. It's a button when it does something (scroll, open, add);
 * otherwise an inert chip whose title says why (e.g. concept cards arrive in M3).
 */
export function RefChip({
  kind,
  children,
  sub,
  title,
  onClick,
}: {
  kind: keyof typeof ICONS;
  children: ReactNode;
  sub?: ReactNode;
  title?: string;
  onClick?: () => void;
}) {
  const Icon = ICONS[kind];
  const cls = cn(
    "inline-flex max-w-full items-center gap-1.5 rounded-full border border-line px-2.5 py-0.5 text-[12.5px]",
    onClick ? "bg-surface hover:bg-surface-2" : "cursor-default bg-bg text-muted",
  );
  const body = (
    <>
      <Icon size={13} strokeWidth={1.7} className="shrink-0" />
      <span className="min-w-0 truncate">{children}</span>
      {sub && <span className="shrink-0 text-[11.5px] text-muted">{sub}</span>}
    </>
  );
  return onClick ? (
    <button type="button" className={cls} title={title} onClick={onClick} data-ref-kind={kind}>
      {body}
    </button>
  ) : (
    <span className={cls} title={title} data-ref-kind={kind}>
      {body}
    </span>
  );
}
