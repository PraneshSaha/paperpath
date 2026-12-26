import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef, type MutableRefObject } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Experiment } from "../../lib/journal";
import type { FileHandle } from "../../routes/journal/Notebook";
import { get } from "../../lib/api";
import { mergeRequirements, TextFile } from "./FileView";

const writes: { path: string; text: string }[] = [];
vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async (p: string) => ({ path: new URLSearchParams(p.split("?")[1]).get("path"), text: "print(1)\n" })),
  put: vi.fn(async (_p: string, b: { path: string; text: string }) => {
    writes.push(b);
    return { ok: true };
  }),
}));
// bus events are handed in by the test
const sse: Record<string, (ev: unknown) => void> = {};
vi.mock("../../lib/sse", () => ({
  useSSE: (fn: (ev: unknown) => void, types: string[]) => {
    for (const t of types) sse[t] = fn;
  },
}));
// Monaco stands in as a textarea
vi.mock("../impl/CodeEditor", () => ({
  default: ({ value, onChange, readOnly, label }: { value: string; onChange?: (v: string) => void; readOnly?: boolean; label: string }) => (
    <textarea aria-label={label} value={value} readOnly={readOnly} onChange={(ev) => onChange?.(ev.target.value)} />
  ),
}));

const e = { id: "exp-0123456789ab", env: { dropped: [] } } as unknown as Experiment;
const place = { kind: "exp", root: "/x" } as const;
const entry = (path: string, over = {}) => ({ name: path, path, kind: "text" as const, size: 9, editable: true, read_only: false, in_snapshot: true, ...over });

function setup(path: string, over = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const handle = createRef<FileHandle | null>() as MutableRefObject<FileHandle | null>;
  const onStatus = vi.fn();
  const ui = (p: string) => (
    <QueryClientProvider client={qc}>
      <TextFile key={p} src={{ kind: "exp", eid: e.id }} entry={entry(p, over)} e={e} place={place} handle={handle} onStatus={onStatus} />
    </QueryClientProvider>
  );
  const r = render(ui(path));
  return { ...r, handle, onStatus, swap: (p: string) => r.rerender(ui(p)) };
}

describe("TextFile", () => {
  it("sends what was typed when another file is picked, before the save timer fires", async () => {
    writes.length = 0;
    const t = setup("main.py");
    const box = (await screen.findByLabelText("main.py")) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "print(2)\n" } });
    t.swap("utils.py"); // the workspace keys the body by path: main.py unmounts
    await waitFor(() => expect(writes).toContainEqual({ path: "main.py", text: "print(2)\n" }));
    expect(await screen.findByLabelText("utils.py")).toBeTruthy();
  });
  it("settles (saves what's typed and waits) when asked before a run or a rename", async () => {
    writes.length = 0;
    const t = setup("main.py");
    fireEvent.change(await screen.findByLabelText("main.py"), { target: { value: "x = 1\n" } });
    await t.handle.current?.settle();
    expect(writes).toEqual([{ path: "main.py", text: "x = 1\n" }]);
    expect(t.onStatus).toHaveBeenLastCalledWith("saved");
  });
  it("is read-only with a reason for a run-written file, and never saves it", async () => {
    writes.length = 0;
    setup("runs/r-1/outputs/log.txt", { editable: false, read_only: true });
    const box = (await screen.findByLabelText("runs/r-1/outputs/log.txt")) as HTMLTextAreaElement;
    expect(box.readOnly).toBe(true);
    expect(screen.getByTestId("ws-read-only").textContent).toMatch(/runs/i);
  });

  describe("requirements.txt and a live install (docs/phases/M9b.md §9b.13)", () => {
    const added = (lines: string[]) => act(() => sse["experiment.requirements"]?.({ type: "experiment.requirements", experiment_id: e.id, added: lines }));
    it("appends the installed line to a pending edit and saves both", async () => {
      writes.length = 0;
      setup("requirements.txt");
      const box = (await screen.findByLabelText("requirements.txt")) as HTMLTextAreaElement;
      fireEvent.change(box, { target: { value: "numpy\nscipy" } }); // typed, not saved yet
      added(["ppzq-dep", "NumPy"]); // numpy is there already (another spelling)
      await waitFor(() => expect(writes).toContainEqual({ path: "requirements.txt", text: "numpy\nscipy\nppzq-dep\n" }));
      expect(box.value).toBe("numpy\nscipy\nppzq-dep\n");
    });
    it("with nothing unsaved, shows the file as the server has it now", async () => {
      writes.length = 0;
      setup("requirements.txt");
      const box = (await screen.findByLabelText("requirements.txt")) as HTMLTextAreaElement;
      vi.mocked(get).mockResolvedValueOnce({ path: "requirements.txt", text: "numpy==1.26.4\nppzq-dep\n" });
      added(["numpy==1.26.4", "ppzq-dep"]);
      await waitFor(() => expect(box.value).toBe("numpy==1.26.4\nppzq-dep\n"));
      expect(writes).toEqual([]); // nothing to save
    });
    it("merges by package name", () => {
      expect(mergeRequirements("numpy  # arrays\n# torch\n", ["numpy==1.26.4", "torch", "a.b"])).toBe("numpy  # arrays\n# torch\ntorch\na.b\n");
      expect(mergeRequirements("a_b>=1", ["A.B"])).toBe("a_b>=1");
      expect(mergeRequirements("", ["x"])).toBe("x\n");
    });
  });
});
