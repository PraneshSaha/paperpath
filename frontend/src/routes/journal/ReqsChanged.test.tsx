import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { InstallView, ReqsDelta } from "../../lib/notebooks";
import { ReqsChanged } from "./Notebook";

const delta = (over: Partial<ReqsDelta> = {}): ReqsDelta => ({ add: [], change: [], remove: [], installable: [], ...over });
const inst = (over: Partial<InstallView> = {}): InstallView => ({ state: "waiting", line: "", result: null, seq: 3, pkgs: ["scikit-image"], ...over });

function show(props: Partial<Parameters<typeof ReqsChanged>[0]> = {}) {
  const fns = { onInstall: vi.fn(), onStopAndStart: vi.fn(), onDismiss: vi.fn() };
  const r = render(<ReqsChanged reqs={null} install={null} watching={false} error={null} busy={false} {...fns} {...props} />);
  const notice = () => screen.queryByTestId("nb-reqs-changed");
  return { ...r, ...fns, notice };
}

describe("ReqsChanged (docs/phases/M9b.md §9b.13)", () => {
  it("offers Install into this kernel for new packages, and Stop and start", () => {
    const t = show({ reqs: delta({ add: ["scikit-image"], installable: ["scikit-image"] }) });
    expect(t.notice()?.dataset.state).toBe("new");
    expect(t.notice()?.textContent).toMatch(/scikit-image/);
    fireEvent.click(screen.getByTestId("nb-install"));
    expect(t.onInstall).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId("nb-stop-start"));
    expect(t.onStopAndStart).toHaveBeenCalledTimes(1);
  });

  it("a removed, changed or non-installable line needs a fresh kernel: Stop and start only", () => {
    for (const d of [delta({ remove: ["opencv-python"] }), delta({ change: ["numpy==1.26.4"] }), delta({ add: ["x; os_name == 'nt'"] })]) {
      const t = show({ reqs: d });
      expect(t.notice()?.dataset.state).toBe("fresh");
      expect(screen.queryByTestId("nb-install")).toBeNull();
      expect(screen.getByTestId("nb-stop-start")).toBeTruthy();
      t.unmount();
    }
  });

  it("a mix offers Install for the installable additions only", () => {
    const t = show({ reqs: delta({ remove: ["opencv-python"], add: ["scikit-image", "y; os_name == 'nt'"], installable: ["scikit-image"] }) });
    expect(t.notice()?.dataset.state).toBe("fresh");
    expect(screen.getByTestId("nb-install")).toBeTruthy();
    expect(t.notice()?.textContent).toMatch(/opencv-python/);
  });

  it("while installing, only the disabled Install button; while waiting, pressing again withdraws", () => {
    const t = show({ install: inst({ state: "installing", line: "Resolved 1 package" }), reqs: delta({ add: ["scikit-image"], installable: ["scikit-image"] }) });
    expect(t.notice()?.dataset.state).toBe("installing");
    const btns = screen.getAllByRole("button");
    expect(btns).toHaveLength(1);
    expect((btns[0] as HTMLButtonElement).disabled).toBe(true);
    t.unmount();
    const w = show({ install: inst({ state: "waiting" }) });
    expect(w.notice()?.dataset.state).toBe("waiting");
    fireEvent.click(screen.getByTestId("nb-install"));
    expect(w.onInstall).toHaveBeenCalledTimes(1);
  });

  it("once an install this page started is done: a good callout with Dismiss", () => {
    const result = { running: false as const, save: true, items: [{ req: "scikit-image", name: "scikit-image", status: "installed" as const, version: "0.24", loaded: null, message: "" }] };
    const t = show({ install: inst({ state: "done", result }), watching: true });
    expect(t.notice()?.dataset.state).toBe("installed");
    fireEvent.click(screen.getByTestId("nb-reqs-dismiss"));
    expect(t.onDismiss).toHaveBeenCalledTimes(1);
    t.unmount();
    // not watched (the page reloaded): nothing left to say
    const r = show({ install: inst({ state: "done", result }), watching: false });
    expect(r.notice()).toBeNull();
  });

  it("a failed install says why, with Try again and Stop and start", () => {
    const result = { running: false as const, save: true, items: [{ req: "scikit-imge", name: "scikit-imge", status: "failed" as const, version: null, loaded: null, message: "Nothing was installed." }] };
    const t = show({ install: inst({ state: "done", result }), watching: true, reqs: delta({ add: ["scikit-imge"], installable: ["scikit-imge"] }) });
    expect(t.notice()?.dataset.state).toBe("failed");
    fireEvent.click(screen.getByTestId("nb-install"));
    expect(t.onInstall).toHaveBeenCalled();
    expect(screen.getByTestId("nb-stop-start")).toBeTruthy();
  });

  it("can't be pressed while a kernel action is in flight", () => {
    const t = show({ busy: true, reqs: delta({ add: ["a"], installable: ["a"] }) });
    for (const b of screen.getAllByRole("button")) {
      expect((b as HTMLButtonElement).disabled).toBe(true);
      fireEvent.click(b);
    }
    expect(t.onInstall).not.toHaveBeenCalled();
    expect(t.onStopAndStart).not.toHaveBeenCalled();
  });
});
