/** A live install's output in a notebook cell (docs/phases/M9b.md §9b.13): `%pip install …` shows a spinner
 * while it runs, then one row per package: ready in this kernel (good), already loaded so Restart to use it
 * (warn, with Restart; after the Restart it says the new version is in use), installed but needing a fresh
 * kernel (warn), already here (good), or what went wrong / what to do instead (bad / warn). */
import { Button } from "../ui/button";
import type { Output, PipItem } from "../../lib/notebooks";

type Pip = Extract<Output, { k: "pip" }>;
const TONE: Record<PipItem["status"], "good" | "warn" | "bad"> = {
  installed: "good",
  restart: "warn",
  stop_start: "warn",
  already: "good",
  failed: "bad",
  refused: "warn",
};
const ICON = { good: "✓", warn: "⚠", bad: "✗" } as const;

export function PipResult({
  o,
  running,
  restarted,
  onRestart,
}: {
  o: Pip;
  /** the cell is running now (an "installing" output of a cell that isn't running shows nothing) */
  running: boolean;
  /** the kernel restarted since this cell ran: a `restart` row says the new version is in use */
  restarted: boolean;
  onRestart: () => void;
}) {
  if (o.running) {
    if (!running) return null;
    return (
      <div className="nb-pip-run" data-testid="nb-pip" data-state="running">
        <span className="spin" aria-hidden="true" /> Installing {o.reqs.join(", ")} into this kernel…
      </div>
    );
  }
  let restartShown = false;
  return (
    <>
      {o.items.map((it, i) => {
        const done = it.status === "restart" && restarted;
        const tone = done ? "good" : TONE[it.status];
        const showRestart = it.status === "restart" && !restarted && !restartShown;
        if (showRestart) restartShown = true;
        return (
          <div key={i} className="nb-pip" data-testid="nb-pip" data-state={done ? "restarted" : it.status} data-tone={tone}>
            <i aria-hidden="true">{ICON[tone]}</i>
            <span className="min-w-0 flex-1">
              <Line it={it} save={o.save} restarted={done} />
            </span>
            {showRestart && (
              <Button size="sm" onClick={onRestart} data-testid="nb-pip-restart">
                Restart
              </Button>
            )}
          </div>
        );
      })}
    </>
  );
}

function Line({ it, save, restarted }: { it: PipItem; save: boolean; restarted: boolean }) {
  const name = it.name || it.req;
  const saved = save ? "added to requirements.txt" : "not saved to requirements.txt";
  switch (it.status) {
    case "installed":
      return (
        <>
          <b>
            {name} {it.version}
          </b>{" "}
          is ready in this kernel · {saved}
        </>
      );
    case "restart":
      return restarted ? (
        <>
          Kernel restarted · <b>{name} {it.version}</b> is in use.
        </>
      ) : (
        <>
          {name} {it.loaded ?? ""} is already loaded in this kernel. <b>Restart the kernel</b> to use {it.version}; what you installed stays.
        </>
      );
    case "stop_start":
      return (
        <>
          <b>
            {name} {it.version}
          </b>{" "}
          was installed, but it can't load in this kernel: Stop and start to use it.
        </>
      );
    case "already":
      return (
        <>
          <b>
            {name} {it.version}
          </b>{" "}
          is already here.
        </>
      );
    case "failed":
      return <>{it.message || "Nothing was installed; requirements.txt is unchanged."}</>;
    case "refused":
      return <>{it.message}</>;
  }
}
