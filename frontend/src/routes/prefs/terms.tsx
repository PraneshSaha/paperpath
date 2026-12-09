import { Callout } from "../../components/ui/callout";
import { Pill } from "../../components/ui/pill";
import type { Catalogue, ProviderKind } from "../../lib/api";

export const isSubscription = (kind: ProviderKind, cat?: Catalogue) =>
  (cat?.terms?.subscription_kinds ?? ["claude_code", "codex"]).includes(kind);

/** Full warning, shown in the provider form when a subscription-login kind is chosen. */
export function TermsWarning({ kind, catalogue }: { kind: ProviderKind; catalogue: Catalogue }) {
  const text = catalogue.terms?.warning[kind];
  if (!text) return null;
  return (
    <Callout tone="warn" title="Not recommended: subscription login">
      {text}{" "}
      {kind === "claude_code" && (
        <a href={catalogue.terms?.url} target="_blank" rel="noreferrer" className="text-accent underline">
          Anthropic's note
        </a>
      )}{" "}
      It can't be the default provider; you can still route individual roles to it.
    </Callout>
  );
}

/** Compact marker for provider cards and role routing. */
export function SubscriptionPill() {
  return (
    <Pill tone="warn" wrap>
      subscription login · at your own risk
    </Pill>
  );
}
