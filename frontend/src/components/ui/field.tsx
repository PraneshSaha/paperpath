import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/** Label above a control, optional hint below. Every form control goes in one. */
export function Field({ label, hint, children, htmlFor, className }: { label: string; hint?: ReactNode; children: ReactNode; htmlFor?: string; className?: string }) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      <label className="text-[12.5px] font-medium" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {hint && <span className="text-xs text-muted">{hint}</span>}
    </div>
  );
}

/** Checkbox with its label on the right, vertically centred. */
export function CheckboxField({
  label,
  checked,
  onChange,
  disabled = false,
}: {
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className={`inline-flex items-center gap-2 self-start text-[13px] ${disabled ? "text-muted" : ""}`}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

export function ErrorText({ error, testId }: { error: unknown; testId?: string }) {
  if (!error) return null;
  return (
    <p role="alert" className="text-[13px] text-bad" data-testid={testId}>
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}
