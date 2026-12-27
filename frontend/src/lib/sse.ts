/** One multiplexed EventSource for the whole app, with reconnect and gap detection. */
import { useEffect, useRef } from "react";
import { refreshToken, token } from "./api";

export interface BusEvent {
  seq: number;
  type: string;
  [k: string]: unknown;
}
type Listener = (e: BusEvent) => void;
type StatusListener = (s: SseStatus) => void;
export type SseStatus = "connecting" | "open" | "reconnecting";

export const EVENT_TYPES = [
  "job.status",
  "job.progress",
  "job.log",
  "agent.delta",
  "library.changed",
  "answers.changed", // Find answers (M12): {item_id, status, stage?}
  "annotations.changed",
  "qa.delta",
  "qa.ref",
  "qa.done",
  "qa.error",
  "path.step",
  "path.status",
  "path.changed",
  "quiz.changed",
  "review.changed",
  "habit.changed",
  "impl.changed",
  "impl.log",
  "impl.env",
  "impl.data",
  "socratic.error",
  "socratic.changed",
  "passes.changed",
  "steps.changed",
  "mechanisms.changed", // pass 4's suggested mechanisms (M16): {paper_id, suggestion_id, status}
  "compute.changed",
  "journal.changed",
  "experiment.requirements", // a live install added lines to requirements.txt (M9b §9b.13): {experiment_id, added}
  "agents.changed",
  "discussion.delta",
  "discussion.turn",
  "discussion.changed",
  "discussion.error",
  "notebook.changed",
  "notebook.kernel",
  "notebook.renamed",
  "volumes.changed",
  "volumes.add", // adding files to a volume (M9c §c.12): {volume_id, state, phase, done, total, n, message}
  "overflow",
] as const;

export class EventStream {
  private es: EventSource | null = null;
  private listeners = new Set<Listener>();
  private statusListeners = new Set<StatusListener>();
  private reconnectListeners = new Set<() => void>();
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;
  lastSeq = 0;
  gaps = 0;
  status: SseStatus = "connecting";

  constructor(
    private url: () => string = () =>
      `/api/events?t=${encodeURIComponent(token())}`,
    private factory: (u: string) => EventSource = (u) => new EventSource(u),
    private delay: (attempt: number) => number = (a) =>
      Math.min(10_000, 500 * 2 ** a),
    private refresh: () => Promise<unknown> = () => refreshToken(),
  ) {}

  start(): void {
    this.closed = false;
    this.connect();
  }

  private setStatus(s: SseStatus): void {
    this.status = s;
    this.statusListeners.forEach((l) => l(s));
  }

  private connect(): void {
    const es = this.factory(this.url());
    this.es = es;
    es.addEventListener("hello", () => {
      const wasDown = this.status === "reconnecting";
      this.attempt = 0;
      this.setStatus("open");
      if (wasDown) this.reconnectListeners.forEach((l) => l());
    });
    for (const t of EVENT_TYPES)
      es.addEventListener(t, (m) => this.dispatch((m as MessageEvent).data));
    es.onerror = () => {
      es.close();
      if (this.closed) return;
      this.setStatus("reconnecting");
      // the server may have restarted with a new token: pick it up before the next attempt
      this.timer = setTimeout(
        () => void this.refresh().finally(() => !this.closed && this.connect()),
        this.delay(this.attempt++),
      );
    };
  }

  dispatch(raw: string): void {
    let ev: BusEvent;
    try {
      ev = JSON.parse(raw) as BusEvent;
    } catch {
      return;
    }
    // seq restarts at 1 when the server restarts; a jump forward means events were dropped
    if (ev.seq > this.lastSeq + 1 && this.lastSeq !== 0) this.gaps++;
    // only seq 1 is a restart; any other lower number is a late event, which mustn't wind lastSeq back
    this.lastSeq = ev.seq === 1 ? 1 : Math.max(this.lastSeq, ev.seq);
    this.listeners.forEach((l) => l(ev));
  }

  subscribe(l: Listener): () => void {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  }

  /** Called after a reconnect, when data on screen may be stale (e.g. the server restarted). */
  onReconnect(l: () => void): () => void {
    this.reconnectListeners.add(l);
    return () => this.reconnectListeners.delete(l);
  }

  onStatus(l: StatusListener): () => void {
    this.statusListeners.add(l);
    return () => this.statusListeners.delete(l);
  }

  stop(): void {
    this.closed = true;
    if (this.timer) clearTimeout(this.timer);
    this.es?.close();
  }
}

let shared: EventStream | null = null;
export function eventStream(): EventStream {
  if (!shared) {
    shared = new EventStream();
    shared.start();
  }
  return shared;
}

/** Subscribe to bus events (optionally filtered by type) for the life of the component. */
export function useSSE(onEvent: Listener, types?: readonly string[]): void {
  const ref = useRef(onEvent);
  ref.current = onEvent;
  const key = types?.join(",") ?? "";
  useEffect(() => {
    const wanted = key ? new Set(key.split(",")) : null;
    return eventStream().subscribe((e) => {
      if (!wanted || wanted.has(e.type)) ref.current(e);
    });
  }, [key]);
}
