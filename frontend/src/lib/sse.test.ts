import { describe, expect, it, vi } from "vitest";
import { EventStream, type BusEvent } from "./sse";

class FakeES {
  static all: FakeES[] = [];
  handlers: Record<string, ((m: MessageEvent) => void)[]> = {};
  onerror: (() => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeES.all.push(this);
  }
  addEventListener(t: string, h: (m: MessageEvent) => void) {
    (this.handlers[t] ??= []).push(h);
  }
  emit(t: string, data: unknown) {
    this.handlers[t]?.forEach((h) => h({ data: JSON.stringify(data) } as MessageEvent));
  }
  close() {
    this.closed = true;
  }
}

function make() {
  FakeES.all = [];
  const s = new EventStream(
    () => "/api/events?t=tok",
    (u) => new FakeES(u) as unknown as EventSource,
    () => 10,
    () => Promise.resolve(false),
  );
  return s;
}

describe("EventStream", () => {
  it("passes the token in the query string and dispatches typed events in order", () => {
    const s = make();
    const got: BusEvent[] = [];
    s.subscribe((e) => got.push(e));
    s.start();
    const es = FakeES.all[0];
    expect(es.url).toBe("/api/events?t=tok");
    es.emit("hello", {});
    expect(s.status).toBe("open");
    es.emit("job.progress", { seq: 1, type: "job.progress", progress: 0.1 });
    es.emit("job.status", { seq: 2, type: "job.status", status: "running" });
    expect(got.map((e) => e.seq)).toEqual([1, 2]);
    expect(s.gaps).toBe(0);
  });

  it("counts gaps when sequence numbers jump", () => {
    const s = make();
    s.start();
    const es = FakeES.all[0];
    es.emit("job.log", { seq: 1, type: "job.log" });
    es.emit("job.log", { seq: 5, type: "job.log" });
    expect(s.gaps).toBe(1);
    es.emit("job.log", { seq: 1, type: "job.log" }); // server restarted: seq resets, not a gap
    expect(s.gaps).toBe(1);
    expect(s.lastSeq).toBe(1);
  });

  it("reconnects with backoff after an error, and stop() ends it", async () => {
    vi.useFakeTimers();
    const s = make();
    const statuses: string[] = [];
    s.onStatus((x) => statuses.push(x));
    s.start();
    FakeES.all[0].onerror?.();
    expect(FakeES.all[0].closed).toBe(true);
    expect(statuses).toContain("reconnecting");
    await vi.advanceTimersByTimeAsync(10);
    expect(FakeES.all).toHaveLength(2);
    FakeES.all[1].emit("hello", {});
    expect(s.status).toBe("open");
    s.stop();
    FakeES.all[1].onerror?.();
    await vi.advanceTimersByTimeAsync(100);
    expect(FakeES.all).toHaveLength(2);
    vi.useRealTimers();
  });

  it("ignores malformed payloads", () => {
    const s = make();
    const fn = vi.fn();
    s.subscribe(fn);
    s.dispatch("not json");
    expect(fn).not.toHaveBeenCalled();
  });

  it("refreshes the token before reconnecting and tells listeners once it's back", async () => {
    vi.useFakeTimers();
    FakeES.all = [];
    const refresh = vi.fn(() => Promise.resolve(true));
    const s = new EventStream(() => "/api/events?t=tok", (u) => new FakeES(u) as unknown as EventSource, () => 10, refresh);
    const back = vi.fn();
    s.onReconnect(back);
    s.start();
    FakeES.all[0].emit("hello", {});
    expect(back).not.toHaveBeenCalled(); // first connect is not a reconnect
    FakeES.all[0].onerror?.();
    await vi.advanceTimersByTimeAsync(10);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(FakeES.all).toHaveLength(2);
    FakeES.all[1].emit("hello", {});
    expect(back).toHaveBeenCalledTimes(1);
    s.stop();
    vi.useRealTimers();
  });
});
