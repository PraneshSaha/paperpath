import { create } from "zustand";

/** An optional button in the toast ("Show"), for a step that saved something out of view. */
export interface ToastAction {
  label: string;
  run: () => void;
}

interface ToastState {
  message: string | null;
  action: ToastAction | null;
  show: (m: string, action?: ToastAction) => void;
  hide: () => void;
}

let timer: ReturnType<typeof setTimeout> | undefined;
export const useToast = create<ToastState>((set) => ({
  message: null,
  action: null,
  show: (message, action) => {
    set({ message, action: action ?? null });
    clearTimeout(timer);
    timer = setTimeout(() => set({ message: null, action: null }), action ? 4000 : 2400);
  },
  hide: () => {
    clearTimeout(timer);
    set({ message: null, action: null });
  },
}));

export function Toaster() {
  const message = useToast((s) => s.message);
  const action = useToast((s) => s.action);
  const hide = useToast((s) => s.hide);
  if (!message) return null;
  return (
    <div role="status" className="fixed bottom-5 left-1/2 z-[100] flex -translate-x-1/2 items-center gap-3 rounded-lg bg-fg px-4 py-2 font-medium text-bg shadow-[var(--shadow)]">
      {message}
      {action && (
        <button
          type="button"
          className="underline underline-offset-2"
          onClick={() => {
            action.run();
            hide();
          }}
        >
          {action.label}
        </button>
      )}
    </div>
  );
}
