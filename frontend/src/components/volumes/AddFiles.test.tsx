import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { prunedByAdd, joinRel, type PickItem, type Volume } from "../../lib/volumes";
import { AddFilesDrawer } from "./AddFiles";

// the API under lib/volumes: GET /volumes → the list; POST /system/pick → `picked`; POST …/add → running
let picked: PickItem[] = [];
const posted = vi.fn();
vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async () => ({ volumes: [], bytes: 1e9, quota: 40e9, clones: true, desktop: true })),
  post: vi.fn(async (path: string, body: unknown) => {
    posted(path, body);
    if (path === "/system/pick") return { items: picked };
    return { state: "running", phase: "copying", done: 0, total: 10, from: 3, n: null, message: null, refused: [], refused_count: 0, dropped: [] };
  }),
}));
vi.mock("../../lib/sse", () => ({ useSSE: () => undefined }));

const ver = (n: number, over = {}) => ({ n, files: 1, bytes: 1, state: "ready", run_id: null, session_id: null, note: null, pinned: false, held: false, created_at: "2026-12-25T10:00:00Z", ...over });
const volume = (over: Partial<Volume> = {}): Volume => ({
  id: "vol-0123456789ab",
  name: "kth-walking",
  env_name: "PP_VOL_KTH_WALKING",
  keep_versions: 3,
  checkpoint_glob: null,
  created_at: "2026-12-25T10:00:00Z",
  latest: 3,
  files: 1,
  bytes: 18_000,
  versions: [ver(3), ver(2), ver(1)],
  top: [{ name: "labels.csv", files: 1, bytes: 18_000 }],
  last_used: null,
  writer: null,
  checkpoint: null,
  adding: null,
  ...over,
});
const zipItem: PickItem = { name: "walking.zip", path: "/Users/x/Downloads/walking.zip", display: "~/Downloads/walking.zip", folder: false, files: 1, bytes: 231e6, refused: [], refused_count: 0, zip: { files: 100, bytes: 233e6, folder: "walking", encrypted: false } };
const csvItem: PickItem = { name: "labels.csv", path: "/Users/x/Downloads/labels.csv", display: "~/Downloads/labels.csv", folder: false, files: 1, bytes: 18_000, refused: ["bad\\name"], refused_count: 1, zip: null };

function renderDrawer(v: Volume, desktop = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AddFilesDrawer v={v} desktop={desktop} onClose={() => undefined} />
    </QueryClientProvider>,
  );
}

describe("prunedByAdd", () => {
  it("names the versions an add pushes out, never pinned or in-use ones", () => {
    expect(prunedByAdd(volume())).toEqual([1]);
    expect(prunedByAdd(volume({ keep_versions: 1 }))).toEqual([1, 2, 3]);
    expect(prunedByAdd(volume({ versions: [ver(3), ver(2), ver(1, { pinned: true })] }))).toEqual([]);
    expect(prunedByAdd(volume({ keep_versions: 2, versions: [ver(3), ver(2, { held: true }), ver(1)] }))).toEqual([1]);
    expect(prunedByAdd(volume({ keep_versions: 10 }))).toEqual([]);
  });
  it("joins paths inside the volume without stray slashes", () => {
    expect(joinRel("raw/", "/kth", "", "a.avi")).toBe("raw/kth/a.avi");
  });
});

describe("AddFilesDrawer", () => {
  beforeEach(() => {
    posted.mockReset();
    picked = [zipItem, csvItem];
  });

  it("lists what was picked and sums it up: unzip, clashes, refused names, what gets pruned", async () => {
    renderDrawer(volume());
    fireEvent.click(screen.getByTestId("add-pick-files"));
    await waitFor(() => expect(screen.getByTestId("add-items")).toBeTruthy());
    expect(screen.getByTestId("add-items").textContent).toContain("~/Downloads/walking.zip");
    const sum = () => screen.getByTestId("add-summary").textContent ?? "";
    expect(sum()).toMatch(/v4 will be v3 plus 101 files/); // the zip counts as its 100 clips
    expect(sum()).toMatch(/replace them in v4/); // labels.csv is there already
    expect(screen.getByTestId("add-refused").textContent).toContain("bad\\name");
    expect(screen.getByTestId("add-prune").textContent).toMatch(/v1 will be removed/);
    fireEvent.click(screen.getByTestId("add-unzip"));
    expect(sum()).toMatch(/plus 2 files/); // the zip itself, unzip off
  });

  it("Save sends the picked paths, the folder and unzip, then shows progress", async () => {
    renderDrawer(volume());
    fireEvent.click(screen.getByTestId("add-pick-files"));
    await waitFor(() => screen.getByTestId("add-items"));
    fireEvent.change(screen.getByTestId("add-into"), { target: { value: "raw" } });
    fireEvent.click(screen.getByTestId("add-save"));
    await waitFor(() => expect(screen.getByTestId("add-progress")).toBeTruthy());
    const add = posted.mock.calls.find((c) => String(c[0]).endsWith("/add"));
    expect(add?.[1]).toEqual({ paths: [zipItem.path, csvItem.path], uploads: [], into: "raw", unzip: true });
    expect(screen.getByTestId("add-stop")).toBeTruthy();
  });

  it("without the Mac's picker, it offers dropping only", () => {
    renderDrawer(volume(), false);
    expect(screen.queryByTestId("add-pick-files")).toBeNull();
    expect(screen.getByTestId("add-drop").textContent).toMatch(/Drop files or folders/);
  });

  it("a reopened drawer shows an add that is still running", () => {
    renderDrawer(volume({ adding: { state: "running", phase: "copying", done: 5, total: 10, from: 3, n: null, message: null, refused: [], refused_count: 0, dropped: [] } }));
    expect(screen.getByTestId("add-progress").textContent).toMatch(/50%/);
  });
});
