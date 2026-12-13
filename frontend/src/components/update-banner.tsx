import { useAppUpdate } from "../lib/appUpdate";
import { Button } from "./ui/button";
import { Callout } from "./ui/callout";

/** PaperPath was restarted with a newer version: this tab still shows the old screens until it reloads. */
export function UpdateBanner() {
  const stale = useAppUpdate((s) => s.stale);
  if (!stale) return null;
  return (
    <div className="sticky top-0 z-50 p-3" data-testid="update-banner">
      <Callout tone="warn">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span>PaperPath has been updated. Reload this tab to see the new version; until then some changes won't show here.</span>
          <Button size="sm" variant="primary" onClick={() => window.location.reload()}>
            Reload
          </Button>
        </div>
      </Callout>
    </div>
  );
}
