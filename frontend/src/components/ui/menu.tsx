import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "../../lib/utils";
import { Button, type ButtonProps } from "./button";
import { Popover, anchorOf, type Anchor } from "./popover";

/** One menu entry. `soon` disables it and says which milestone brings it (layout stays stable as features land). */
export function MenuItem({
  children,
  onSelect,
  icon,
  soon,
  danger,
  disabled,
  hint,
  title,
}: {
  children: ReactNode;
  onSelect?: () => void;
  icon?: ReactNode;
  soon?: string;
  danger?: boolean;
  disabled?: boolean;
  hint?: ReactNode;
  /** Tooltip, e.g. why the item is disabled. */
  title?: string;
}) {
  const off = disabled || Boolean(soon);
  return (
    <button
      type="button"
      role="menuitem"
      disabled={off}
      title={soon ? `Coming in ${soon}` : title}
      onClick={onSelect}
      className={cn(
        "flex h-[var(--h-control-sm)] w-full items-center gap-2 rounded-md px-2 text-left text-[13px] hover:bg-surface-2 focus-visible:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-55 disabled:hover:bg-transparent",
        danger && "text-bad",
      )}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {soon && <span className="text-[11px] text-muted">{soon}</span>}
      {hint && !soon && <span className="text-[11px] text-muted">{hint}</span>}
    </button>
  );
}

/** Arrow keys move between items; Home/End jump. */
export function menuKeys(e: KeyboardEvent<HTMLElement>): void {
  const items = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not([disabled])')];
  const i = items.indexOf(document.activeElement as HTMLButtonElement);
  const go = (k: number) => {
    e.preventDefault();
    items[(k + items.length) % items.length]?.focus();
  };
  if (e.key === "ArrowDown") go(i + 1);
  else if (e.key === "ArrowUp") go(i - 1);
  else if (e.key === "Home") go(0);
  else if (e.key === "End") go(items.length - 1);
}

/** A list of MenuItems (inside a Popover or a selection menu). */
export function MenuList({ children, label }: { children: ReactNode; label: string }) {
  return (
    <div role="menu" aria-label={label} className="flex flex-col gap-0.5" onKeyDown={menuKeys}>
      {children}
    </div>
  );
}

/** A button that opens a menu. Items close the menu when chosen. */
export function Menu({
  label,
  trigger,
  children,
  buttonProps,
  width = 240,
}: {
  label: string;
  trigger: ReactNode;
  children: (close: () => void) => ReactNode;
  buttonProps?: ButtonProps;
  width?: number;
}) {
  const btn = useRef<HTMLButtonElement>(null);
  const [anchor, setAnchor] = useState<Anchor | null>(null);
  const close = () => setAnchor(null);
  return (
    <>
      <Button
        ref={btn}
        aria-haspopup="menu"
        aria-expanded={Boolean(anchor)}
        onClick={() => (anchor ? close() : btn.current && setAnchor(anchorOf(btn.current)))}
        {...buttonProps}
      >
        {trigger}
      </Button>
      {anchor && (
        <Popover anchor={anchor} onClose={close} label={label} width={width} className="p-1.5">
          <MenuList label={label}>{children(close)}</MenuList>
        </Popover>
      )}
    </>
  );
}
