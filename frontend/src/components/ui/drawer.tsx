import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "./button";

/**
 * A side panel over the page (paper details, arXiv search, watch-a-folder). Full width under 640px.
 * Radix handles focus trapping, Esc and returning focus.
 */
export function Drawer({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  onEscapeKeyDown,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  /** Esc before Radix closes the drawer: preventDefault keeps it open (an input inside that handles Esc itself). */
  onEscapeKeyDown?: (e: KeyboardEvent) => void;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-black/25" />
        <Dialog.Content onEscapeKeyDown={onEscapeKeyDown} className="fixed inset-y-0 right-0 z-[81] flex w-[min(560px,100vw)] flex-col border-l border-line bg-bg shadow-[var(--shadow)] focus:outline-none">
          <div className="flex items-start justify-between gap-3 border-b border-line bg-surface px-5 py-4">
            <div className="flex min-w-0 flex-col gap-0.5">
              <Dialog.Title className="text-[16px] font-semibold">{title}</Dialog.Title>
              {description ? (
                <Dialog.Description className="text-[13px] text-muted">{description}</Dialog.Description>
              ) : (
                <Dialog.Description className="sr-only">Details</Dialog.Description>
              )}
            </div>
            <Dialog.Close asChild>
              <Button variant="ghost" size="sm" aria-label="Close">
                <X size={16} strokeWidth={1.6} />
              </Button>
            </Dialog.Close>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-5">{children}</div>
          {footer && <div className="border-t border-line bg-surface px-5 py-3">{footer}</div>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
