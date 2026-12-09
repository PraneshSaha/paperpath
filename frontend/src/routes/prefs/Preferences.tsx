import { Outlet } from "@tanstack/react-router";
import { SoonPanel } from "../../components/coming-soon";
import { Page } from "../../components/ui/page";
import { TabNav, type Tab } from "../../components/ui/tabs";

const TABS: readonly Tab[] = [
  ["/preferences/providers", "AI providers"],
  ["/preferences/roles", "Agent roles"],
  ["/preferences/data-sources", "Data sources"],
  ["/preferences/agents", "Agents"],
  ["/preferences/library", "Library"],
  ["/preferences/reader", "Reader"],
  ["/preferences/compute", "Compute"],
  ["/preferences/habit", "Habit"],
];

export function Preferences() {
  return (
    <Page narrow title="Preferences" subtitle="Everything stays on this machine except calls to the providers and data sources you choose.">
      <TabNav tabs={TABS} label="Preferences" />
      <Outlet />
    </Page>
  );
}

export function PrefsSoon({ what, milestone }: { what: string; milestone: string }) {
  return <SoonPanel milestone={milestone}>{what}</SoonPanel>;
}
