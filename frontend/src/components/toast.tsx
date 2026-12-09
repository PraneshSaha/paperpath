import { create } from "zustand";

interface ToastState {
  message: string | null;
  show: (m: string) => void;
}

let timer: ReturnType<typeof setTimeout> | undefined;
export const useToast = create<ToastState>((set) => ({
  message: null,
  show: (message) => {
    set({ message });
    clearTimeout(timer);
    timer = setTimeout(() => set({ message: null }), 2400);
  },
}));

export function Toaster() {
  const message = useToast((s) => s.message);
  if (!message) return null;
  return (
    <div role="status" className="fixed bottom-5 left-1/2 z-[100] -translate-x-1/2 rounded-lg bg-fg px-4 py-2 font-medium text-bg shadow-[var(--shadow)]">
      {message}
    </div>
  );
}
