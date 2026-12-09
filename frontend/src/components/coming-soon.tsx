import type { ReactNode } from "react";
import { Card, Label } from "./ui/card";
import { Page } from "./ui/page";

/** Placeholder panel for a feature that lands in a later milestone. Used bare inside tabs, or as a page. */
export function SoonPanel({ milestone, children }: { milestone: string; children: ReactNode }) {
  return (
    <Card dashed className="items-start gap-1.5">
      <Label>Coming in {milestone}</Label>
      <p className="max-w-prose text-muted">{children}</p>
    </Card>
  );
}

export function ComingSoon({ title, milestone, children }: { title: string; milestone: string; children?: ReactNode }) {
  return (
    <Page title={title}>
      <SoonPanel milestone={milestone}>{children}</SoonPanel>
    </Page>
  );
}
