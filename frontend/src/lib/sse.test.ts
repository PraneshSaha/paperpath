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
    this.emitRaw(t, JSON.stringify(data));
  }
  emitRaw(t: string, raw: string) {
    this.handlers[t]?.forEach((h) => h({ data: raw } as MessageEvent));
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

  it("drops a malformed payload from the wire without breaking the stream or its sequence", () => {
    const s = make();
    const got: number[] = [];
    s.subscribe((e) => got.push(e.seq));
    s.start();
    const es = FakeES.all[0];
    es.emit("hello", {});
    es.emit("job.log", { seq: 1, type: "job.log" });
    es.emitRaw("job.log", "not json");
    es.emitRaw("job.progress", '{"seq": 2, "type": "job.prog'); // truncated
    expect(got).toEqual([1]);
    expect(s.lastSeq).toBe(1);
    expect(s.status).toBe("open");
    es.emit("job.log", { seq: 2, type: "job.log" });
    expect(got).toEqual([1, 2]);
    expect(s.gaps).toBe(0);
  });

  it("only listens to known event types", () => {
    const s = make();
    const fn = vi.fn();
    s.subscribe(fn);
    s.start();
    FakeES.all[0].emit("made.up", { seq: 1, type: "made.up" });
    expect(fn).not.toHaveBeenCalled();
    expect(s.lastSeq).toBe(0);
  });

  it("still delivers a late (out-of-order) event and a duplicate, without counting them as gaps", () => {
    const s = make();
    const got: number[] = [];
    s.subscribe((e) => got.push(e.seq));
    s.start();
    const es = FakeES.all[0];
    for (const seq of [1, 2, 4, 3, 3]) es.emit("job.log", { seq, type: "job.log" });
    expect(got).toEqual([1, 2, 4, 3, 3]);
    expect(s.gaps).toBe(1); // only the 2 -> 4 jump
  });

  // Known bug (reported, not fixed): any drop in seq is taken as a server restart, so after a late
  // event the next in-order one is counted as a gap even though nothing was lost.
  it.fails("does not count a false gap after a late event that isn't a reset", () => {
    const s = make();
    s.start();
    const es = FakeES.all[0];
    for (const seq of [1, 2, 3, 5, 4]) es.emit("job.log", { seq, type: "job.log" });
    expect(s.gaps).toBe(1); // 3 -> 5
    es.emit("job.log", { seq: 6, type: "job.log" });
    expect(s.gaps).toBe(1); // 6 follows 5: nothing was dropped
    expect(s.lastSeq).toBe(6);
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
