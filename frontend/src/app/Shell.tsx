import { Link, Outlet, useRouterState } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Cpu, FlaskConical, Home, Layers, Library, Plus, Settings, Waypoints } from "lucide-react";
import { useEffect, useState } from "react";
import { ConceptDrawer } from "../components/path/ConceptDrawer";
import { Toaster } from "../components/toast";
import { UpdateBanner } from "../components/update-banner";
import { useFocusMode } from "../lib/focusMode";
import { Pill } from "../components/ui/pill";
import { get, type Provider } from "../lib/api";
import { dayLabel } from "../lib/journal";
import { habit, localDay, nowReading, readingSub, reminderDue, useReviewCount, useToday } from "../lib/learn";
import { eventStream, type SseStatus } from "../lib/sse";
import { cn } from "../lib/utils";

const NAV = [
  { to: "/", label: "Today", icon: Home, exact: true },
  { to: "/paths", label: "Paths", icon: Waypoints },
  { to: "/library", label: "Library", icon: Library },
  { to: "/research", label: "Research", icon: FlaskConical },
  { to: "/review", label: "Review", icon: Layers },
  { to: "/runs", label: "Runs", icon: Cpu },
  { to: "/preferences", label: "Preferences", icon: Settings },
] as const;

function Logo() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden>
      <rect x="3" y="2" width="14" height="19" rx="2" fill="var(--accent)" />
      <path d="M7 8h6M7 11.5h6M7 15h3.5" stroke="var(--accent-fg)" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="18.5" cy="17.5" r="3.5" fill="var(--flame)" stroke="var(--surface)" strokeWidth="1.5" />
    </svg>
  );
}

function ProviderBadge() {
  const { data } = useQuery({ queryKey: ["providers"], queryFn: () => get<Provider[]>("/providers") });
  const def = data?.find((p) => p.is_default);
  if (!data) return null;
  if (!def)
    return (
      <Link to="/preferences/providers">
        <Pill tone="warn">{data.length ? "No default provider" : "No AI provider yet"}</Pill>
      </Link>
    );
  return (
    <Pill tone="acc">
      <span className="inline-block size-[7px] rounded-full bg-current" />
      {def.name}
      {def.model ? ` · ${def.model}` : ""}
    </Pill>
  );
}

/** "Now reading": papers read lately, newest first, finished ones left out; with none, the current path's
 *  next paper. */
function NowReading({ path }: { path: string }) {
  const list = nowReading(useToday().data);
  if (!list.length)
    return (
      <span className="flex items-center gap-2.5 px-2.5 py-[7px] text-[13px] text-muted max-[760px]:hidden">
        <BookOpen size={16} strokeWidth={1.6} /> Nothing yet
      </span>
    );
  return (
    <div className="flex flex-col gap-0.5 max-[760px]:hidden" data-testid="now-reading-list">
      {list.map((n) => {
        const on = path === `/read/${n.paper_id}`;
        return (
          <Link
            key={n.paper_id}
            to="/read/$paperId"
            params={{ paperId: String(n.paper_id) }}
            search={n.node_id ? { node: n.node_id } : {}}
            title={n.title}
            data-testid="now-reading"
            aria-current={on ? "page" : undefined}
            className={cn(
              "flex items-center gap-2.5 rounded-md px-2.5 py-[7px] text-muted no-underline hover:bg-surface-2 hover:text-fg",
              on && "bg-accent-weak text-accent",
            )}
          >
            <BookOpen size={16} strokeWidth={1.6} className="shrink-0" />
            <span className="flex min-w-0 flex-col leading-tight">
              <b className={cn("truncate text-[13px]", on ? "text-accent" : "text-fg")}>{n.short}</b>
              <small className="text-[11px] text-muted">{readingSub(n, dayLabel)}</small>
            </span>
          </Link>
        );
      })}
    </div>
  );
}

/** The daily reminder (Preferences → Habit): a browser notification while a tab is open, once a day. */
function useReminder() {
  const t = useToday();
  const settings = useQuery({ queryKey: ["habit-settings"], queryFn: habit.settings });
  useEffect(() => {
    const s = settings.data;
    if (!s?.reminder_enabled || typeof Notification === "undefined") return;
    const tick = () => {
      let last: string | null = null;
      try {
        last = localStorage.getItem("pp-reminder-shown");
      } catch {
        /* storage blocked: may show twice, never breaks */
      }
      const now = new Date();
      if (!reminderDue(s, now, Boolean(t.data?.met), last) || Notification.permission !== "granted") return;
      new Notification("PaperPath", { body: `${t.data?.to_go ?? "Some"} points to go today. Your streak is ${t.data?.streak.current ?? 0} days.`, tag: "pp-reminder" });
      try {
        localStorage.setItem("pp-reminder-shown", localDay(now));
      } catch {
        /* ignore */
      }
    };
    tick();
    const id = setInterval(tick, 60_000);
    return () => clearInterval(id);
  }, [settings.data, t.data]);
}

function LiveDot() {
  const [s, setS] = useState<SseStatus>(eventStream().status);
  useEffect(() => eventStream().onStatus(setS), []);
  return (
    <span className="flex items-center gap-1.5 text-xs text-muted" title="live updates from the local server">
      <span className={cn("inline-block size-[7px] rounded-full", s === "open" ? "bg-good" : "bg-warn")} />
      {s === "open" ? "live" : s}
    </span>
  );
}

export function Shell() {
  const path = useRouterState({ select: (s) => s.location.pathname });
  const due = useReviewCount();
  useReminder();
  // experiments and their notebooks keep /journal/… addresses and belong to Research
  const isOn = (to: string, exact?: boolean) => (exact ? path === to : path === to || path.startsWith(`${to}/`) || (to === "/research" && path.startsWith("/journal/")) || (to === "/research" && path.startsWith("/discussions/")));
  const focus = useFocusMode((s) => s.on);
  return (
    <div className={cn("grid h-full", focus ? "grid-cols-1" : "grid-cols-[212px_minmax(0,1fr)] max-[760px]:grid-cols-1 max-[760px]:grid-rows-[auto_minmax(0,1fr)]")}>
      <nav
        aria-label="Main"
        className={cn(
          "flex flex-col gap-0.5 overflow-y-auto border-r border-line bg-surface px-2.5 py-4 max-[760px]:flex-row max-[760px]:border-b max-[760px]:border-r-0 max-[760px]:px-3 max-[760px]:py-2",
          focus && "!hidden",
        )}
      >
        <div className="flex items-center gap-2 px-2 pb-4 text-base font-bold tracking-tight max-[760px]:pb-1">
          <Logo />
          PaperPath
        </div>
        <Link
          to="/paths/new"
          className="mx-1 mb-2.5 inline-flex items-center justify-center gap-1 rounded-[7px] bg-accent px-2.5 py-1 text-[12.5px] font-medium text-accent-fg hover:brightness-110 max-[760px]:order-9 max-[760px]:m-0"
        >
          <Plus size={14} /> New path
        </Link>
        {NAV.map(({ to, label, icon: Icon, ...rest }) => (
          <Link
            key={to}
            to={to}
            aria-current={isOn(to, "exact" in rest) ? "page" : undefined}
            className={cn(
              "flex items-center gap-2.5 whitespace-nowrap rounded-md px-2.5 py-[7px] font-medium text-muted no-underline hover:bg-surface-2 hover:text-fg",
              isOn(to, "exact" in rest) && "bg-accent-weak text-accent hover:bg-accent-weak hover:text-accent",
            )}
          >
            <Icon size={16} strokeWidth={1.6} />
            {label}
            {to === "/review" && due > 0 && (
              <span className="ml-auto rounded-[10px] bg-surface-2 px-[7px] text-[11px] tabular-nums text-muted max-[760px]:hidden" data-testid="nav-review-count" aria-label={`${due} due`}>
                {due}
              </span>
            )}
          </Link>
        ))}
        <div className="mx-1.5 my-2.5 h-px bg-line max-[760px]:hidden" />
        <span className="label px-2.5 max-[760px]:hidden">Now reading</span>
        <NowReading path={path} />
        <div className="mt-auto flex flex-col items-start gap-1.5 p-2.5 text-xs text-muted max-[760px]:hidden">
          <ProviderBadge />
          <LiveDot />
        </div>
      </nav>
      <main className="relative min-w-0 overflow-y-auto">
        <UpdateBanner />
        <Outlet />
      </main>
      <Toaster />
      <ConceptDrawer />
    </div>
  );
}
