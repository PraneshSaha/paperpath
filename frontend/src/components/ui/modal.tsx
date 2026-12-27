import * as Dialog from "@radix-ui/react-dialog";
import type { ReactNode, RefObject } from "react";

/**
 * A centred question that needs an answer before going on ("Replace your answers?", "Reopen?"). Radix traps
 * focus, closes on Esc (that's the cancel) and gives focus back. `initialFocus`: the safe choice, focused on
 * open (Keep mine, Cancel). Width min(620px, 100% − 32px); the footer's buttons sit at the end.
 */
export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  initialFocus,
  testId,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer: ReactNode;
  initialFocus?: RefObject<HTMLElement | null>;
  testId?: string;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/35" />
        <Dialog.Content
          data-testid={testId}
          onOpenAutoFocus={(e) => {
            if (!initialFocus?.current) return;
            e.preventDefault();
            initialFocus.current.focus();
          }}
          className="modal fixed left-1/2 top-1/2 z-[91] flex max-h-[calc(100vh-32px)] w-[min(620px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-y-auto rounded-[var(--radius-card)] border border-line bg-surface p-4 shadow-[var(--shadow)] focus:outline-none"
        >
          <Dialog.Title className="text-[16px] font-semibold">{title}</Dialog.Title>
          {description ? <Dialog.Description className="text-[13px] text-muted">{description}</Dialog.Description> : <Dialog.Description className="sr-only">{title}</Dialog.Description>}
          {children}
          <div className="flex flex-wrap justify-end gap-1.5">{footer}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
