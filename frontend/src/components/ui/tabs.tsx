import { Link, useRouterState, type LinkProps } from "@tanstack/react-router";

export type Tab = readonly [to: NonNullable<LinkProps["to"]>, label: string];

/** Route-backed tab strip: each tab is a typed route; the active one follows the current path. */
export function TabNav({ tabs, label }: { tabs: readonly Tab[]; label: string }) {
  const path = useRouterState({ select: (s) => s.location.pathname });
  return (
    <nav className="tabs" aria-label={label}>
      {tabs.map(([to, text]) => {
        const on = path === to;
        return (
          <Link key={to} to={to} className={on ? "on" : ""} aria-current={on ? "page" : undefined}>
            {text}
          </Link>
        );
      })}
    </nav>
  );
}
