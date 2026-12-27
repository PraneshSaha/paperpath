import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { FileSource } from "../../lib/journal";
import { SourceMarks, sourceLine } from "./FilePane";
import { TreeDir, TreeRow } from "./FileTree";
import { TickTree } from "./ForkFrom";

vi.mock("../../lib/api", async (orig) => ({
  ...(await orig<typeof import("../../lib/api")>()),
  get: vi.fn(async (p: string) => {
    const q = new URLSearchParams(p.split("?")[1] ?? "");
    const dir = q.get("dir") ?? "";
    const offset = Number(q.get("offset") ?? 0);
    if (dir === "big") {
      const all = Array.from({ length: 250 }, (_, i) => ({ name: `f${i}.py`, path: `big/f${i}.py`, kind: "text", read_only: false, in_snapshot: true }));
      const page = all.slice(offset, offset + 200);
      return { root: "/x", dir, entries: page, more: all.length - offset - page.length };
    }
    if (dir === "src") return { root: "/x", dir, entries: [{ name: "a.py", path: "src/a.py", kind: "text", read_only: false, in_snapshot: true }], more: 0 };
    if (dir === "empty") return { root: "/x", dir, entries: [], more: 0 };
    return {
      root: "/x",
      dir,
      entries: [
        { name: "src", path: "src", kind: "dir", read_only: false, in_snapshot: true },
        { name: "outputs", path: "outputs", kind: "dir", read_only: true, in_snapshot: false },
        { name: "requirements.txt", path: "requirements.txt", kind: "text", read_only: false, in_snapshot: true },
      ],
      more: 0,
    };
  }),
}));

const wrap = (n: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{n}</QueryClientProvider>);

describe("TreeDir", () => {
  it("pages 200 at a time with Show more, and says Empty for an empty folder", async () => {
    wrap(<TreeDir source={{ kind: "exp", eid: "exp-1" }} dir="big" depth={0} isOpen={() => false} renderRow={(x) => <TreeRow entry={x} depth={0} />} />);
    await waitFor(() => expect(screen.getAllByTestId("file-row")).toHaveLength(200));
    fireEvent.click(screen.getByTestId("pane-more"));
    await waitFor(() => expect(screen.getAllByTestId("file-row")).toHaveLength(250));
    expect(screen.queryByTestId("pane-more")).toBeNull();
  });
  it("an empty folder", async () => {
    wrap(<TreeDir source={{ kind: "exp", eid: "exp-1" }} dir="empty" depth={0} isOpen={() => false} renderRow={(x) => <TreeRow entry={x} depth={0} />} />);
    expect(await screen.findByText("Empty")).toBeTruthy();
  });
});

describe("TickTree", () => {
  it("ticks by rules: run-written folders and requirements.txt can't be changed; opening a folder lists it", async () => {
    const onRules = vi.fn();
    const onOpen = vi.fn();
    const r = wrap(<TickTree eid="exp-1" rules={{ "": true }} onRules={onRules} open={new Set()} onOpen={onOpen} />);
    const out = (await screen.findByLabelText("Copy outputs")) as HTMLInputElement;
    expect(out.disabled && !out.checked).toBe(true);
    const req = screen.getByLabelText("Copy requirements.txt") as HTMLInputElement;
    expect(req.disabled && req.checked).toBe(true);
    expect(screen.getByText("merged below")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Copy src"));
    expect(onRules).toHaveBeenCalledWith({ "": true, src: false });
    fireEvent.click(screen.getByRole("button", { name: "Open src" }));
    expect(onOpen).toHaveBeenCalled();
    r.rerender(
      <QueryClientProvider client={new QueryClient()}>
        <TickTree eid="exp-1" rules={{ "": true, "src/a.py": false }} onRules={onRules} open={new Set(["src"])} onOpen={onOpen} />
      </QueryClientProvider>,
    );
    const a = (await screen.findByLabelText("Copy src/a.py")) as HTMLInputElement;
    expect(a.checked).toBe(false);
    expect((screen.getByLabelText("Copy src") as HTMLInputElement).getAttribute("aria-checked")).toBe("mixed");
  });
});

describe("a copied file's marks", () => {
  const src: FileSource = { experiment_id: "exp-2", title: "CPC audio encoder", path: "src/model.py", deleted: false, changed: true, available: true };
  it("name the source and say when it changed", () => {
    render(<SourceMarks src={src} />);
    expect(screen.getByTestId("fork-glyph").getAttribute("aria-label")).toMatch(/CPC audio encoder.*src\/model\.py.*changed/);
    expect(screen.getByTestId("changed-dot")).toBeTruthy();
    expect(sourceLine({ ...src, changed: false, deleted: true })).toMatch(/removed/);
    expect(sourceLine({ ...src, changed: false })).not.toMatch(/changed/);
  });
});
