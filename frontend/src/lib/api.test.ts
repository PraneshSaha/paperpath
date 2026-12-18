import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, _setToken, api, del, download, fileName, post, readToken } from "./api";
import { useAppUpdate } from "./appUpdate";

const fetchMock = vi.fn();

beforeEach(() => {
  _setToken("tok-123");
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  _setToken(null);
});

const res = (status: number, body?: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("api", () => {
  it("reads the token from the meta tag the backend injects", () => {
    document.head.innerHTML = '<meta name="paperpath-token" content="abc">';
    expect(readToken()).toBe("abc");
  });

  it("sends the token header and JSON body", async () => {
    fetchMock.mockResolvedValue(res(200, { id: "p1" }));
    const out = await post<{ id: string }>("/providers", { name: "x" });
    expect(out.id).toBe("p1");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/providers");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("x-paperpath-token")).toBe("tok-123");
    expect(new Headers(init.headers).get("content-type")).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ name: "x" });
  });

  it("handles 204 No Content", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await expect(del("/providers/x")).resolves.toBeUndefined();
  });

  it("surfaces FastAPI detail strings and validation lists", async () => {
    fetchMock.mockResolvedValueOnce(res(422, { detail: "an API key is required for kind=api" }));
    await expect(api("/providers")).rejects.toMatchObject({ status: 422, message: "an API key is required for kind=api" });
    fetchMock.mockResolvedValueOnce(res(422, { detail: [{ msg: "field required" }, { msg: "bad email" }] }));
    await expect(api("/x")).rejects.toThrow("field required; bad email");
  });

  it("lets a network failure reject as is, without a token refresh or retry", async () => {
    const boom = new TypeError("Failed to fetch");
    fetchMock.mockRejectedValue(boom);
    const err = await api("/settings").catch((e: unknown) => e);
    expect(err).toBe(boom);
    expect(err).not.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("turns a 500 with a non-JSON body into an ApiError carrying the status and raw body", async () => {
    fetchMock.mockResolvedValue(new Response("Internal Server Error\n<traceback>", { status: 500, headers: { "content-type": "text/plain" } }));
    const err = (await api("/library").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(500);
    expect(err.body).toBe("Internal Server Error\n<traceback>");
    expect(err.message).toMatch(/500/);
    // a 500 is not a token problem: no refresh round-trip
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("a 500 with an empty body still rejects", async () => {
    fetchMock.mockResolvedValue(new Response("", { status: 500 }));
    await expect(api("/x")).rejects.toMatchObject({ status: 500, body: undefined });
  });

  it("explains a stale token", async () => {
    fetchMock.mockImplementation(async () => res(403, { error: "bad_token" })); // page has no new token either
    const err = (await api("/x").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toMatch(/Reload the page/);
  });

  it("after a server restart, picks up the new token from the page and retries once", async () => {
    const page = new Response('<html><head><meta name="paperpath-token" content="tok-new"></head></html>', { status: 200 });
    fetchMock
      .mockResolvedValueOnce(res(403, { error: "bad_token" }))
      .mockResolvedValueOnce(page)
      .mockResolvedValueOnce(res(200, { ok: true }));
    expect(await api<{ ok: boolean }>("/settings")).toEqual({ ok: true });
    expect(fetchMock.mock.calls[1][0]).toBe("/");
    expect(new Headers(fetchMock.mock.calls[2][1].headers).get("x-paperpath-token")).toBe("tok-new");
  });

  it("a 403 with an unchanged token is reported, not retried forever", async () => {
    const page = new Response('<meta name="paperpath-token" content="tok-123">', { status: 200 });
    fetchMock.mockResolvedValueOnce(res(403, { error: "bad_token" })).mockResolvedValueOnce(page);
    await expect(api("/settings")).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("a restart with new page code", () => {
  const page = (script: string) =>
    new Response(`<html><head><meta name="paperpath-token" content="tok-new"><script type="module" src="${script}"></script></head></html>`, { status: 200 });
  beforeEach(() => {
    document.head.innerHTML = '<script type="module" src="/assets/index-OLD.js"></script>';
    useAppUpdate.setState({ stale: false });
  });

  it("marks the tab as running old code, and still retries with the new token", async () => {
    fetchMock.mockResolvedValueOnce(res(403, { error: "bad_token" })).mockResolvedValueOnce(page("/assets/index-NEW.js")).mockResolvedValueOnce(res(200, { ok: true }));
    expect(await api<{ ok: boolean }>("/settings")).toEqual({ ok: true });
    expect(useAppUpdate.getState().stale).toBe(true);
  });

  it("a restart with the same code is not an update", async () => {
    fetchMock.mockResolvedValueOnce(res(403, { error: "bad_token" })).mockResolvedValueOnce(page("/assets/index-OLD.js")).mockResolvedValueOnce(res(200, { ok: true }));
    await api("/settings");
    expect(useAppUpdate.getState().stale).toBe(false);
  });
});

describe("download", () => {
  it("fetches with the token header (never in the URL) and saves under the server's file name", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.download);
    });
    fetchMock.mockResolvedValue(new Response("# notes", { status: 200, headers: { "content-disposition": 'attachment; filename="r-cnn.notes.md"' } }));
    await expect(download("/papers/3/notes.md", "notes.md")).resolves.toBe("r-cnn.notes.md");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/papers/3/notes.md");
    expect(new Headers(init.headers).get("x-paperpath-token")).toBe("tok-123");
    expect(clicked).toEqual(["r-cnn.notes.md"]);
  });

  it("falls back to the given name, and surfaces the server's message on failure", async () => {
    expect(fileName(null)).toBeNull();
    expect(fileName('attachment; filename="a.md"')).toBe("a.md");
    fetchMock.mockResolvedValue(res(404, { detail: "That paper isn't in the library." }));
    await expect(download("/papers/9/notes.md", "notes.md")).rejects.toThrow(/isn't in the library/);
  });
});
