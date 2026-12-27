import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../lib/api";
import type { Clash, ForkPlan } from "../../lib/journal";
import { forkRequest, forkTitle, renameError, resolveCount } from "./ForkFrom";
import { ExperimentForm } from "./StartExperiment";

vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<typeof import("@tanstack/react-router")>()),
  Link: ({ children, search: _s, params: _p, to: _t, ...rest }: { children: ReactNode; search?: unknown; params?: unknown; to?: string }) => <a {...rest}>{children}</a>,
  useNavigate: () => vi.fn(),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => {} }));

const A = "exp-aaaaaaaaaaaa";
const B = "exp-bbbbbbbbbbbb";
const opt = (eid: string, path: string, over = {}) => ({ experiment_id: eid, path, size: 10, sha256: eid, renamable: true, suggest: path.replace(".py", `_${eid.slice(4, 7)}.py`), ...over });
const clash = (path: string, over: Partial<Clash> = {}): Clash => ({ path, key: path.toLowerCase(), main: false, folder_from: [], options: [opt(A, path), opt(B, path)], identical: false, renamable: true, ...over });
function plan(over: Partial<ForkPlan> = {}): ForkPlan {
  return {
    digest: "d1",
    parents: [
      { id: A, title: "CPC audio encoder", status: "done", short: "audio", files: 4, total: 6, bytes: 4000, requirements: true },
      { id: B, title: "Contrastive vision probe", status: "running", short: "vision", files: 2, total: 2, bytes: 2000, requirements: true },
    ],
    clashes: [clash("main.py", { main: true }), clash("model.py")],
    requirements: {
      lines: [{ name: "numpy", line: "numpy", from: [A, B] }, { name: "torch", line: null, from: [A, B] }],
      conflicts: [{ name: "torch", options: [{ line: "torch==2.1", from: [A] }, { line: "torch==2.4", from: [B] }] }],
      installed: [],
      never_installed: [],
      verbatim: null,
    },
    volumes: { items: [{ volume_id: "vol-1", name: "librispeech", modes: { [A]: "rw" }, conflict: false }], conflicts: [] },
    notebooks: { count: 0, bytes: 0, byte_cloned: [] },
    totals: { files: 5, bytes: 6000, over_snapshot: false },
    prefill: { title: "", hypothesis: "Audio and vision share features.", papers: [{ id: 7, title: "CPC", year: 2018 }], command: "python main.py", timeout_s: 600 },
    warnings: [],
    ...over,
  };
}

describe("fork choices", () => {
  it("rename names follow the file rules and can't collide", () => {
    const c = clash("model.py");
    expect(renameError(c, B, "model_vision.py")).toBeNull();
    expect(renameError(c, B, "")).toBeTruthy();
    expect(renameError(c, B, "src/x.py")).toBeTruthy();
    expect(renameError(c, B, ".model.py")).toBeTruthy();
    expect(renameError(c, B, "model.bin")).toBeTruthy();
    expect(renameError(c, B, "main.py")).toBeTruthy();
    expect(renameError(c, B, "model.py", [c])).toBeTruthy();
    const nb = clash("a.ipynb");
    expect(renameError(nb, B, "b.ipynb")).toBeNull();
    expect(renameError(nb, B, "b.py")).toBeTruthy();
  });
  it("main.py defaults to the first parent; other clashes and pins stay open until chosen", () => {
    const p = plan();
    expect(resolveCount(p, {}, {})).toBe(2); // model.py + torch
    expect(resolveCount(p, { "model.py": { kind: "take", eid: B } }, { torch: "torch==2.4" })).toBe(0);
    expect(resolveCount(p, { "model.py": { kind: "both", eid: B, to: "bad/name" } }, { torch: "x" })).toBe(1);
  });
  it("the request: keep-both takes the other copy and renames this one; leave-out drops all; volumes default read-only", () => {
    const p = plan({ clashes: [clash("main.py", { main: true }), clash("model.py"), clash("u.py")] });
    const r = forkRequest(p, [], false, { "model.py": { kind: "both", eid: B, to: " model_b.py " }, "u.py": { kind: "leave" } }, { torch: "torch==2.4" }, {});
    expect(r.clashes).toContainEqual({ path: "main.py", take: A });
    expect(r.clashes).toContainEqual({ path: "model.py", take: A });
    expect(r.clashes).toContainEqual({ path: "model.py", rename: { experiment_id: B, to: "model_b.py" } });
    expect(r.clashes.filter((c) => c.path === "u.py" && "leave_out" in c)).toHaveLength(2);
    expect(r.volumes).toEqual([{ volume_id: "vol-1", mode: "ro" }]);
    expect(forkRequest(p, [], false, {}, {}, { "vol-1": "off" }).volumes).toEqual([]);
    expect(forkTitle(["A"])).toMatch(/A.*fork/);
    expect(forkTitle(["A", "B"])).toBe("A + B");
  });
});

// ---- the drawer ---------------------------------------------------------------------------------------
const calls: { path: string; body: unknown }[] = [];
let createFails: (() => never) | null = null;
let current = plan();
vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async (p: string) => {
    if (p.startsWith("/runners")) return { runners: [] };
    if (p.startsWith("/experiments?") || p === "/experiments") return { experiments: [{ id: B, title: "Contrastive vision probe", status: "running", papers: [], parents: [] }], lineage: { nodes: [], edges: [] } };
    if (p.includes("/tree")) return { root: "/x", dir: "", entries: [{ name: "main.py", path: "main.py", kind: "text", read_only: false, in_snapshot: true, size: 5 }, { name: "runs", path: "runs", kind: "dir", read_only: true, in_snapshot: false }], more: 0 };
    return {};
  }),
  post: vi.fn(async (p: string, body: unknown) => {
    calls.push({ path: p, body });
    if (p === "/experiments/fork-plan") return current;
    if (p === "/experiments") {
      if (createFails) createFails();
      return { id: "exp-cccccccccccc" };
    }
    return {};
  }),
}));

function ui() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ExperimentForm onClose={() => {}} forkFrom={{ id: A, title: "CPC audio encoder" }} canFork />
    </QueryClientProvider>,
  );
}

describe("the fork drawer", () => {
  beforeEach(() => {
    calls.length = 0;
    createFails = null;
    current = plan();
  });
  it("starts with everything ticked, prefills, holds Create until clashes and pins are chosen, then sends the choices", async () => {
    current = plan({ parents: [plan().parents[0]], clashes: [], requirements: { ...plan().requirements, lines: [], conflicts: [] }, prefill: { ...plan().prefill, hypothesis: "Learn audio." } });
    ui();
    await waitFor(() => expect(calls.some((c) => c.path === "/experiments/fork-plan")).toBe(true), { timeout: 2000 });
    const first = calls.find((c) => c.path === "/experiments/fork-plan")!.body as { parents: { include: string[] }[] };
    expect(first.parents[0].include).toEqual([""]);
    expect(((await screen.findByLabelText("Title")) as HTMLInputElement).value).toMatch(/CPC audio encoder/);
    await waitFor(() => expect((screen.getByLabelText("Hypothesis or question") as HTMLTextAreaElement).value).toBe("Learn audio."));
    // run-written folders can't be ticked
    expect((await screen.findByLabelText("Copy runs")).hasAttribute("disabled")).toBe(true);
    expect(screen.getByTestId("fork-volume").textContent).toMatch(/librispeech/);
    expect(screen.getByRole("button", { name: "Read-only" }).getAttribute("aria-pressed")).toBe("true");
    const create = screen.getByTestId("create-experiment");
    await waitFor(() => expect(create.hasAttribute("disabled")).toBe(false));
    fireEvent.click(create);
    await waitFor(() => expect(calls.some((c) => c.path === "/experiments")).toBe(true));
    const body = calls.find((c) => c.path === "/experiments")!.body as { fork: { digest: string; volumes: unknown[] }; paper_ids: number[] };
    expect(body.fork.digest).toBe("d1");
    expect(body.fork.volumes).toEqual([{ volume_id: "vol-1", mode: "ro" }]);
    expect(body.paper_ids).toContain(7);
  });
  it("a read-write volume says both write it; a conflict blocks Create until a pin is picked", async () => {
    current = plan({ clashes: [] });
    ui();
    const create = await screen.findByTestId("create-experiment");
    await screen.findByTestId("req-conflict");
    expect(create.hasAttribute("disabled")).toBe(true);
    expect(screen.getByTestId("fork-footer").textContent).toMatch(/1 to resolve/);
    fireEvent.click(screen.getByRole("radio", { name: /torch==2\.4/ }));
    await waitFor(() => expect(create.hasAttribute("disabled")).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Read-write" }));
    expect(screen.getByTestId("shared-writer")).toBeTruthy();
  });
  it("a clash needs a pick; keep-both prefills a name and checks it", async () => {
    current = plan({ requirements: { ...plan().requirements, lines: [], conflicts: [] } });
    ui();
    const box = await screen.findByText("model.py");
    const card = box.closest("[data-testid=clash]") as HTMLElement;
    const create = screen.getByTestId("create-experiment");
    expect(create.hasAttribute("disabled")).toBe(true);
    fireEvent.click(within(card).getByRole("radio", { name: /Keep both/ }));
    const name = within(card).getByTestId("clash-rename") as HTMLInputElement;
    expect(name.value).toMatch(/\.py$/);
    await waitFor(() => expect(create.hasAttribute("disabled")).toBe(false));
    fireEvent.change(name, { target: { value: "main.py" } });
    expect(within(card).getByRole("alert")).toBeTruthy();
    expect(create.hasAttribute("disabled")).toBe(true);
  });
  it("a 409 shows the fresh plan, says what changed, and keeps the choices", async () => {
    current = plan({ parents: [plan().parents[0]], clashes: [], requirements: { ...plan().requirements, lines: [], conflicts: [] } });
    const fresh = plan({ digest: "d2", parents: [plan().parents[0]], clashes: [], requirements: { ...plan().requirements, lines: [], conflicts: [] }, totals: { files: 9, bytes: 1, over_snapshot: false } });
    createFails = () => {
      throw new ApiError(409, "changed", { detail: { message: "Files changed since you picked them: check again.", plan: fresh, removed: [] } });
    };
    ui();
    const create = await screen.findByTestId("create-experiment");
    await waitFor(() => expect(create.hasAttribute("disabled")).toBe(false));
    await act(async () => fireEvent.click(create));
    expect(await screen.findByTestId("fork-changed")).toBeTruthy();
    await waitFor(() => expect(screen.getByTestId("fork-footer").textContent).toMatch(/9 files/));
  });
});
