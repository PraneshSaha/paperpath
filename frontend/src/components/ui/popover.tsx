import { type CSSProperties, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { cn } from "../../lib/utils";

export interface Anchor {
  /** viewport coordinates of the thing the popover points at */
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/**
 * A floating panel anchored to a rect (a selection, a citation marker, a button). It flips above when
 * there's no room below, stays inside the viewport, and closes on Esc or an outside click. Focus moves
 * into it when `autoFocus` (to a `data-autofocus` child if there is one) and goes back on close.
 */
export function Popover({
  anchor,
  onClose,
  children,
  label,
  className,
  autoFocus = true,
  width = 320,
  grow,
}: {
  anchor: Anchor;
  onClose: () => void;
  children: ReactNode;
  label: string;
  className?: string;
  autoFocus?: boolean;
  width?: number;
  /** Content that grows after opening (a streamed answer): the most it can grow by, in px. The side is then
   * chosen for that size and the popover is pinned to the anchor, growing away from it; `--pop-room` says
   * how tall it may get, for the content to cap itself and scroll. */
  grow?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top?: number; bottom?: number; room?: number } | null>(null);
  const close = useRef(onClose);
  close.current = onClose;

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const place = () => {
      // the content's own height (scrollHeight: a capped popover still reports what it needs)
      const h = el.scrollHeight;
      const vh = window.innerHeight;
      const w = Math.min(width, window.innerWidth - 16);
      const left = Math.max(8, Math.min(anchor.left, window.innerWidth - w - 8));
      if (grow) {
        const below = vh - anchor.bottom - 6 - 8;
        const above = anchor.top - 6 - 8;
        const down = below >= h + grow || below >= above;
        const room = Math.max(160, down ? below : above);
        setPos(down ? { left, top: anchor.bottom + 6, room } : { left, bottom: vh - anchor.top + 6, room });
        return;
      }
      // below the anchor if it fits, else above if that fits, else as low as still fits on screen (it may
      // cover the anchor); taller than the screen: capped and scrolls
      const room = vh - 16;
      const fit = Math.min(h, room);
      let top = anchor.bottom + 6;
      if (top + fit > vh - 8) top = anchor.top - fit - 6 >= 8 ? anchor.top - fit - 6 : vh - fit - 8;
      setPos({ left, top: Math.max(8, top), room: h > room ? room : undefined });
    };
    place();
    if (typeof ResizeObserver === "undefined") return;
    // content that changes size after opening (a form replacing a menu, an error line) is placed again
    const ro = new ResizeObserver(() => place());
    const watch = () => {
      ro.observe(el);
      for (const child of Array.from(el.children)) ro.observe(child);
    };
    watch();
    const mo = new MutationObserver(() => {
      watch();
      place();
    });
    mo.observe(el, { childList: true });
    return () => {
      ro.disconnect();
      mo.disconnect();
    };
  }, [anchor.left, anchor.top, anchor.bottom, width, grow]);

  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    // a child can claim focus with data-autofocus (a note editor); otherwise the first control gets it
    const el = ref.current;
    if (autoFocus && el) (el.querySelector<HTMLElement>("[data-autofocus]") ?? el.querySelector<HTMLElement>("button:not([disabled]), [href], input, textarea, select"))?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        close.current();
      }
    };
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) close.current();
    };
    document.addEventListener("keydown", onKey, true);
    // next tick: the click that opened us must not close us
    const t = setTimeout(() => document.addEventListener("mousedown", onDown), 0);
    return () => {
      clearTimeout(t);
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("mousedown", onDown);
      // no scroll: the opener may have moved out of view on purpose (e.g. a citation jump)
      if (autoFocus && prev && document.contains(prev)) prev.focus({ preventScroll: true });
    };
  }, [autoFocus]);

  return createPortal(
    <div
      ref={ref}
      role="dialog"
      aria-label={label}
      style={{
        left: pos?.left ?? -9999,
        top: pos ? pos.top : -9999,
        bottom: pos?.bottom,
        width: Math.min(width, window.innerWidth - 16),
        ...(pos?.room ? ({ "--pop-room": `${pos.room}px`, maxHeight: pos.room, overflowY: grow ? undefined : "auto" } as CSSProperties) : {}),
      }}
      className={cn("fixed z-[90] flex flex-col gap-2 rounded-[var(--radius-card)] border border-line bg-surface p-3 shadow-[var(--shadow)]", className)}
    >
      {children}
    </div>,
    document.body,
  );
}

/** Anchor from a DOM element. */
export function anchorOf(el: Element): Anchor {
  const r = el.getBoundingClientRect();
  return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
}
