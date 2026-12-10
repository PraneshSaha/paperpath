import { Link, Outlet, useRouterState } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Home, Layers, Library, Plus, Settings, Waypoints } from "lucide-react";
import { useEffect, useState } from "react";
import { ConceptDrawer } from "../components/path/ConceptDrawer";
import { Toaster } from "../components/toast";
import { Pill } from "../components/ui/pill";
import { get, type Provider } from "../lib/api";
import { eventStream, type SseStatus } from "../lib/sse";
import { cn } from "../lib/utils";

const NAV = [
  { to: "/", label: "Today", icon: Home, exact: true },
  { to: "/paths", label: "Paths", icon: Waypoints },
  { to: "/library", label: "Library", icon: Library },
  { to: "/review", label: "Review", icon: Layers },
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
  const isOn = (to: string, exact?: boolean) => (exact ? path === to : path === to || path.startsWith(`${to}/`));
  return (
    <div className="grid h-full grid-cols-[212px_minmax(0,1fr)] max-[760px]:grid-cols-1 max-[760px]:grid-rows-[auto_minmax(0,1fr)]">
      <nav
        aria-label="Main"
        className="flex flex-col gap-0.5 overflow-y-auto border-r border-line bg-surface px-2.5 py-4 max-[760px]:flex-row max-[760px]:border-b max-[760px]:border-r-0 max-[760px]:px-3 max-[760px]:py-2"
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
          </Link>
        ))}
        <div className="mx-1.5 my-2.5 h-px bg-line max-[760px]:hidden" />
        <span className="label px-2.5 max-[760px]:hidden">Now reading</span>
        <span className="flex items-center gap-2.5 px-2.5 py-[7px] text-[13px] text-muted max-[760px]:hidden">
          <BookOpen size={16} strokeWidth={1.6} /> Nothing yet
        </span>
        <div className="mt-auto flex flex-col items-start gap-1.5 p-2.5 text-xs text-muted max-[760px]:hidden">
          <ProviderBadge />
          <LiveDot />
        </div>
      </nav>
      <main className="relative min-w-0 overflow-y-auto">
        <Outlet />
      </main>
      <Toaster />
      <ConceptDrawer />
    </div>
  );
}
