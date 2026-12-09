import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes, Ref } from "react";
import { cn } from "../../lib/utils";

/** Heights come from --h-control / --h-control-sm so buttons line up with inputs and selects. */
const button = cva(
  "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-[var(--radius-control)] border font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "border-line bg-surface hover:bg-surface-2",
        primary: "border-accent bg-accent text-accent-fg hover:brightness-110",
        ghost: "border-transparent bg-transparent hover:bg-surface-2",
        danger: "border-line bg-surface text-bad hover:bg-bad-weak",
      },
      size: { md: "h-[var(--h-control)] px-[13px]", sm: "h-[var(--h-control-sm)] px-[9px] text-[12.5px]" },
    },
    defaultVariants: { variant: "default", size: "md" },
  },
);

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof button> {
  asChild?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

export function Button({ className, variant, size, asChild, type, ...props }: ButtonProps) {
  const Comp = asChild ? Slot : "button";
  return <Comp className={cn(button({ variant, size }), className)} type={asChild ? undefined : (type ?? "button")} {...props} />;
}
